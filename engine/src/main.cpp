#include "pdf_reader.h"
#include "pdf_writer.h"

#include <opencv2/opencv.hpp>
#include <opencv2/features2d.hpp>
#include <opencv2/calib3d.hpp>
#include <opencv2/quality.hpp>
#include <opencv2/img_hash.hpp>

#include <string>
#include <vector>
#include <cmath>
#include <cstdio>
#include <print>
#include <algorithm>
#include <filesystem>
#include <fstream>
#include <utility>

struct Config {
    int    dpi              = 150;
    double ssimThreshold    = 0.90;
    int    minArea          = 200;
    double aspectTolerance  = 0.15;
    double globalSsimMin    = 0.40;
    int    thumbSize        = 128;

    double matchMinScore    = 0.65;
    double dpSkipPenalty    = 0.40;
};
static const Config CFG;

struct PagePair { int idxA = -1; int idxB = -1; double score = 0.0; };

struct OutPage { cv::Mat img; double w_pts, h_pts; };

void draw_cloud_rect(cv::Mat& img, const cv::Rect& rect, cv::Scalar color = {0, 0, 255}, int thickness = 2, int radius = 10, int delta = 8) {
    static std::vector<double> cos_lut(541), sin_lut(541);
    static bool lut_init = false;
    if (!lut_init) {
        for (int i = 0; i <= 540; i++) {
            cos_lut[i] = std::cos(i * CV_PI / 180.0);
            sin_lut[i] = std::sin(i * CV_PI / 180.0);
        }
        lut_init = true;
    }
    int step = radius * 2;
    int x0 = rect.x, y0 = rect.y;
    int x1 = x0 + (rect.width  / step) * step;
    int y1 = y0 + (rect.height / step) * step;
    std::vector<cv::Point> pts;
    pts.reserve(1000);
    for (int a = 90;  a <= 360; a += delta) pts.push_back({cvRound(x0 + radius*cos_lut[a]), cvRound(y0 + radius*sin_lut[a])});
    for (int x = x0+step; x < x1; x += step)
        for (int a = 180; a <= 360; a += delta) pts.push_back({cvRound(x  + radius*cos_lut[a]), cvRound(y0 + radius*sin_lut[a])});
    for (int a = 180; a <= 450; a += delta) pts.push_back({cvRound(x1 + radius*cos_lut[a]), cvRound(y0 + radius*sin_lut[a])});
    for (int y = y0+step; y < y1; y += step)
        for (int a = 270; a <= 450; a += delta) pts.push_back({cvRound(x1 + radius*cos_lut[a]), cvRound(y  + radius*sin_lut[a])});
    for (int a = 270; a <= 540; a += delta) pts.push_back({cvRound(x1 + radius*cos_lut[a]), cvRound(y1 + radius*sin_lut[a])});
    for (int x = x1-step; x > x0; x -= step)
        for (int a = 0;   a <= 180; a += delta) pts.push_back({cvRound(x  + radius*cos_lut[a]), cvRound(y1 + radius*sin_lut[a])});
    for (int a = 0;   a <= 270; a += delta) pts.push_back({cvRound(x0 + radius*cos_lut[a]), cvRound(y1 + radius*sin_lut[a])});
    for (int y = y1-step; y > y0; y -= step)
        for (int a = 90;  a <= 270; a += delta) pts.push_back({cvRound(x0 + radius*cos_lut[a]), cvRound(y  + radius*sin_lut[a])});
    cv::polylines(img, pts, true, color, thickness, cv::LINE_AA);
}

void draw_centered_text(cv::Mat& img, const std::string& text, cv::Scalar color) {
    double scale = 1.8; int thickness = 3, baseline = 0;
    int font = cv::FONT_HERSHEY_SIMPLEX;
    cv::Size sz = cv::getTextSize(text, font, scale, thickness, &baseline);
    cv::putText(img, text, {(img.cols-sz.width)/2, (img.rows+sz.height)/2},
                font, scale, color, thickness, cv::LINE_AA);
}

cv::Mat make_notice_page(int w, int h, const std::string& text, cv::Scalar color) {
    cv::Mat page(h, w, CV_8UC3, cv::Scalar(255, 255, 255));
    draw_centered_text(page, text, color);
    return page;
}

double pageSimilarity(const cv::Mat& thumbA, const cv::Mat& thumbB, double arA, double arB) {
    double arDiff = std::abs(arA - arB) / std::max(arA, arB);
    if (arDiff > 0.20) return 0.0;

    static auto hasher = cv::img_hash::PHash::create();
    cv::Mat h1, h2;
    hasher->compute(thumbA, h1);
    hasher->compute(thumbB, h2);
    double hashDist = hasher->compare(h1, h2);
    double hashScore = 1.0 - (hashDist / 64.0);

    cv::Mat gA, gB;
    cv::cvtColor(thumbA, gA, cv::COLOR_BGR2GRAY);
    cv::cvtColor(thumbB, gB, cv::COLOR_BGR2GRAY);

    cv::Mat histA, histB;
    int histSize = 64;
    float range[] = {0, 256};
    const float* ranges = {range};
    cv::calcHist(&gA, 1, nullptr, cv::Mat(), histA, 1, &histSize, &ranges);
    cv::calcHist(&gB, 1, nullptr, cv::Mat(), histB, 1, &histSize, &ranges);
    cv::normalize(histA, histA, 0, 1, cv::NORM_MINMAX);
    cv::normalize(histB, histB, 0, 1, cv::NORM_MINMAX);
    double histScore = cv::compareHist(histA, histB, cv::HISTCMP_CORREL);
    histScore = (histScore + 1.0) / 2.0;

    double score = 0.70 * hashScore + 0.30 * histScore;

    return score;
}

std::vector<PagePair> matchPageSequence(const std::vector<cv::Mat>& thumbsA, const std::vector<double>& arsA, const std::vector<cv::Mat>& thumbsB, const std::vector<double>& arsB) {
    int nA = (int)thumbsA.size();
    int nB = (int)thumbsB.size();

    std::vector<std::vector<double>> sim(nA, std::vector<double>(nB));
    std::print("  [match] Calculating the similarity matrix {}x{}...\n", nA, nB);
    for (int i = 0; i < nA; i++)
        for (int j = 0; j < nB; j++)
            sim[i][j] = pageSimilarity(thumbsA[i], thumbsB[j], arsA[i], arsB[j]);

    const double SKIP = CFG.dpSkipPenalty;

    std::vector<std::vector<double>> dp  (nA+1, std::vector<double>(nB+1, -1e18));
    std::vector<std::vector<int>>    from(nA+1, std::vector<int>   (nB+1, -1));

    dp[0][0] = 0.0;
    for (int i = 1; i <= nA; i++) { dp[i][0] = dp[i-1][0] - SKIP; from[i][0] = 1; }
    for (int j = 1; j <= nB; j++) { dp[0][j] = dp[0][j-1] - SKIP; from[0][j] = 2; }

    for (int i = 1; i <= nA; i++) {
        for (int j = 1; j <= nB; j++) {
            double s     = sim[i-1][j-1];
            double matchScore = (s >= CFG.matchMinScore) ? s : (s - SKIP);

            double diag  = dp[i-1][j-1] + matchScore;
            double skipA = dp[i-1][j]   - SKIP;
            double skipB = dp[i][j-1]   - SKIP;

            if (diag >= skipA && diag >= skipB) { dp[i][j] = diag;  from[i][j] = 0; }
            else if (skipA   >= skipB)          { dp[i][j] = skipA; from[i][j] = 1; }
            else                                { dp[i][j] = skipB; from[i][j] = 2; }
        }
    }

    std::vector<PagePair> result;
    int i = nA, j = nB;
    while (i > 0 || j > 0) {
        int f = from[i][j];
        if (f == 0) {
            double s = sim[i-1][j-1];
            if (s >= CFG.matchMinScore) {
                result.push_back({i-1, j-1, s});
            } else {
                result.push_back({i-1, -1,  s});
                result.push_back({-1,  j-1, s});
            }
            i--; j--;
        } else if (f == 1) {
            result.push_back({i-1, -1, 0.0});
            i--;
        } else {
            result.push_back({-1, j-1, 0.0});
            j--;
        }
    }
    std::reverse(result.begin(), result.end());
    return result;
}

bool alignPages(const cv::Mat& ref, cv::Mat& target) {
    cv::Mat g1, g2;
    cv::cvtColor(ref,    g1, cv::COLOR_BGR2GRAY);
    cv::cvtColor(target, g2, cv::COLOR_BGR2GRAY);

    auto detector = cv::SIFT::create(5000);
    std::vector<cv::KeyPoint> kp1, kp2;
    cv::Mat desc1, desc2;
    detector->detectAndCompute(g1, cv::noArray(), kp1, desc1);
    detector->detectAndCompute(g2, cv::noArray(), kp2, desc2);

    if (kp1.size() < 10 || kp2.size() < 10) {
        std::print("  [align] Insufficient key points\n");
        return false;
    }

    auto matcher = cv::DescriptorMatcher::create(cv::DescriptorMatcher::FLANNBASED);
    std::vector<std::vector<cv::DMatch>> knnMatches;
    matcher->knnMatch(desc1, desc2, knnMatches, 2);

    std::vector<cv::DMatch> good;
    for (const auto& m : knnMatches)
        if (m[0].distance < 0.75f * m[1].distance)
            good.push_back(m[0]);

    std::print("  [align] Nice matches: {}\n", good.size());
    if (good.size() < 10) return false;

    std::vector<cv::Point2f> pts1, pts2;
    for (const auto& m : good) {
        pts1.push_back(kp1[m.queryIdx].pt);
        pts2.push_back(kp2[m.trainIdx].pt);
    }

    cv::Mat H = cv::findHomography(pts2, pts1, cv::RANSAC, 5.0);
    if (H.empty()) return false;

    cv::Mat warped, warpedGray, rawDiff, warpedDiff;
    cv::warpPerspective(target, warped, H, ref.size());
    cv::cvtColor(warped, warpedGray, cv::COLOR_BGR2GRAY);
    cv::absdiff(g1, g2, rawDiff);
    cv::absdiff(g1, warpedGray, warpedDiff);
    cv::threshold(rawDiff, rawDiff, 32, 255, cv::THRESH_BINARY);
    cv::threshold(warpedDiff, warpedDiff, 32, 255, cv::THRESH_BINARY);
    int rawMismatch = cv::countNonZero(rawDiff);
    int warpedMismatch = cv::countNonZero(warpedDiff);
    if (warpedMismatch >= rawMismatch * 0.95) {
        std::print("  [align] Keeping original raster ({} vs {} mismatched pixels)\n",
                   rawMismatch, warpedMismatch);
        return false;
    }
    std::print("  [align] Applying registration ({} -> {} mismatched pixels)\n",
               rawMismatch, warpedMismatch);
    target = std::move(warped);
    return true;
}

std::vector<cv::Rect> mergeRects(const std::vector<cv::Rect>& rects, cv::Size imgSize, int margin = 15) {
    if (rects.empty()) return {};
    cv::Mat mask = cv::Mat::zeros(imgSize, CV_8UC1);
    for (const auto& r : rects) {
        cv::Rect e(std::max(0, r.x - margin),
                   std::max(0, r.y - margin),
                   std::min(r.width  + 2*margin, imgSize.width  - std::max(0, r.x-margin)),
                   std::min(r.height + 2*margin, imgSize.height - std::max(0, r.y-margin)));
        cv::rectangle(mask, e, 255, cv::FILLED);
    }
    std::vector<std::vector<cv::Point>> contours;
    cv::findContours(mask, contours, cv::RETR_EXTERNAL, cv::CHAIN_APPROX_SIMPLE);
    std::vector<cv::Rect> merged;
    for (const auto& c : contours)
        merged.push_back(cv::boundingRect(c));
    return merged;
}

cv::Mat comparePages(const cv::Mat& imgA, const cv::Mat& imgB,
                     std::vector<cv::Rect>* regions = nullptr,
                     cv::Mat* alignedB = nullptr,
                     bool* wholePage = nullptr) {
    cv::Mat a = imgA.clone();
    cv::Mat b = imgB.clone();

    double arA = (double)a.cols / a.rows;
    double arB = (double)b.cols / b.rows;
    bool   diffAspect = std::abs(arA - arB) > CFG.aspectTolerance;

    if (!diffAspect && a.size() != b.size())
        cv::resize(b, b, a.size(), 0, 0, cv::INTER_LANCZOS4);

    double globalSsim = 0.0;
    if (!diffAspect) {
        cv::Mat tA, tB, gA, gB;
        cv::resize(a, tA, {CFG.thumbSize, CFG.thumbSize});
        cv::resize(b, tB, {CFG.thumbSize, CFG.thumbSize});
        cv::cvtColor(tA, gA, cv::COLOR_BGR2GRAY);
        cv::cvtColor(tB, gB, cv::COLOR_BGR2GRAY);
        cv::Mat ssimMap;
        globalSsim = cv::quality::QualitySSIM::compute(gA, gB, ssimMap)[0];
    }

    cv::Mat result = imgB.clone();

    if (diffAspect || globalSsim < CFG.globalSsimMin) {
        std::print("  [diff] Very different pages - marking everything\n");
        draw_cloud_rect(result, cv::Rect(8, 8, result.cols-16, result.rows-16), {0,0,255}, 3);
        if (regions) regions->push_back({0, 0, a.cols, a.rows});
        if (alignedB) *alignedB = b;
        if (wholePage) *wholePage = true;
        return result;
    }

    alignPages(a, b);
    if (alignedB) *alignedB = b;

    cv::Mat gray1, gray2;
    cv::cvtColor(a, gray1, cv::COLOR_BGR2GRAY);
    cv::cvtColor(b, gray2, cv::COLOR_BGR2GRAY);

    cv::Mat ssimMap;
    cv::quality::QualitySSIM::compute(gray1, gray2, ssimMap);

    cv::Mat ssim8, binary;
    ssimMap.convertTo(ssim8, CV_8U, 255.0);
    cv::threshold(ssim8, binary,
                  static_cast<int>(CFG.ssimThreshold * 255), 255,
                  cv::THRESH_BINARY_INV);

    cv::Mat kernel = cv::getStructuringElement(cv::MORPH_RECT, {7, 7});
    cv::morphologyEx(binary, binary, cv::MORPH_CLOSE, kernel);
    cv::dilate(binary, binary, kernel, {-1,-1}, 2);

    std::vector<std::vector<cv::Point>> contours;
    cv::findContours(binary, contours, cv::RETR_EXTERNAL, cv::CHAIN_APPROX_SIMPLE);

    std::vector<cv::Rect> rects;
    for (const auto& c : contours) {
        cv::Rect r = cv::boundingRect(c);
        if (r.area() >= CFG.minArea) rects.push_back(r);
    }

    auto merged = mergeRects(rects, a.size());
    for (const auto& r : merged)
        draw_cloud_rect(result, r);
    if (regions) *regions = std::move(merged);

    std::print("  [diff] {} difference(s)\n", rects.size());
    return result;
}

struct DiffRegion {
    int pageA, pageB, outputPage;
    std::string kind, pairImage;
    cv::Rect box;
};

cv::Mat cropRegion(const cv::Mat& image, const cv::Rect& box, bool wholePage,
                   cv::Rect* focusBox = nullptr) {
    cv::Rect bounds(0, 0, image.cols, image.rows);
    cv::Rect crop = bounds;
    if (!wholePage) {
        constexpr int margin = 240;
        crop = cv::Rect(box.x - margin, box.y - margin,
                        box.width + 2*margin, box.height + 2*margin) & bounds;
    }
    if (crop.empty()) return {};
    cv::Mat pixels = image(crop).clone();
    double scale = 1.0;
    if (std::max(pixels.cols, pixels.rows) > 1024) {
        scale = 1024.0 / std::max(pixels.cols, pixels.rows);
        cv::resize(pixels, pixels, {}, scale, scale, cv::INTER_AREA);
    }
    if (focusBox && !wholePage) {
        cv::Rect focus = box & crop;
        *focusBox = cv::Rect(
            cvRound((focus.x - crop.x) * scale),
            cvRound((focus.y - crop.y) * scale),
            std::max(1, cvRound(focus.width * scale)),
            std::max(1, cvRound(focus.height * scale)));
    }
    return pixels;
}

bool writeRegionPair(const std::filesystem::path& path, const cv::Mat& before,
                     const cv::Mat& after, const cv::Rect& box, bool wholePage) {
    cv::Rect focusA, focusB;
    cv::Mat a = cropRegion(before, box, wholePage, &focusA);
    cv::Mat b = cropRegion(after, box, wholePage, &focusB);
    if (a.empty() || b.empty()) return false;
    if (!wholePage) {
        cv::rectangle(a, focusA, {255, 0, 0}, 2);
        cv::rectangle(b, focusB, {255, 0, 0}, 2);
    }
    constexpr int header = 48, gap = 12;
    cv::Mat pair(std::max(a.rows, b.rows) + header, a.cols + gap + b.cols,
                 CV_8UC3, cv::Scalar(255, 255, 255));
    a.copyTo(pair(cv::Rect(0, header, a.cols, a.rows)));
    b.copyTo(pair(cv::Rect(a.cols + gap, header, b.cols, b.rows)));
    cv::putText(pair, "A / BEFORE", {8, 33}, cv::FONT_HERSHEY_SIMPLEX,
                0.85, {0, 0, 0}, 2, cv::LINE_AA);
    cv::putText(pair, "B / AFTER", {a.cols + gap + 8, 33}, cv::FONT_HERSHEY_SIMPLEX,
                0.85, {0, 0, 0}, 2, cv::LINE_AA);
    return cv::imwrite(path.string(), pair);
}

bool writeRegionManifest(const std::string& path, const std::vector<DiffRegion>& regions) {
    std::ofstream file(path);
    if (!file) return false;
    file << "{\"regions\":[";
    for (size_t i = 0; i < regions.size(); ++i) {
        const auto& r = regions[i];
        if (i) file << ',';
        file << "{\"page_a\":" << r.pageA << ",\"page_b\":" << r.pageB
             << ",\"output_page\":" << r.outputPage << ",\"kind\":\"" << r.kind
             << "\",\"x\":" << r.box.x << ",\"y\":" << r.box.y
             << ",\"width\":" << r.box.width << ",\"height\":" << r.box.height
             << ",\"pair_image\":\"" << r.pairImage << "\"}";
    }
    file << "]}\n";
    return file.good();
}

bool writePDF(const std::string& path, const std::vector<OutPage>& pages) {
    if (pages.empty()) return false;

    pdf_writer::PDFWriter     writer;
    pdf_writer::PDFPageConfig cfg;
    cfg.width  = pages[0].w_pts;
    cfg.height = pages[0].h_pts;
    cfg.margin = 0.0;

    if (!writer.beginDocument(path, cfg)) return false;

    std::string basename = path;
    if (auto pos = path.find_last_of("/\\"); pos != std::string::npos)
        basename = path.substr(pos + 1);

    std::vector<std::string> tmps;
    tmps.reserve(pages.size());

    for (size_t i = 0; i < pages.size(); i++) {
        const auto& p = pages[i];
        if (i > 0) writer.newPage(p.w_pts, p.h_pts);
        std::string tmp = "~tmp_" + std::to_string(i) + "_" + basename + ".png";
        cv::imwrite(tmp, p.img);
        writer.addImage(tmp, 0, 0, p.w_pts, p.h_pts, p.img.cols, p.img.rows);
        tmps.push_back(tmp);
        std::print("  {}: page {}/{}\n", path, i+1, pages.size());
    }

    bool ok = writer.endDocument();
    for (const auto& t : tmps) std::remove(t.c_str());
    return ok;
}

int main(int argc, char* argv[]) {
    const std::string pdf1_path      = (argc > 1) ? argv[1] : "document_a.pdf";
    const std::string pdf2_path      = (argc > 2) ? argv[2] : "document_b.pdf";
    const std::string out_comparison = (argc > 3) ? argv[3] : "comparison.pdf";
    const std::string out_a          = (argc > 4) ? argv[4] : "output_a.pdf";
    const std::string out_b          = (argc > 5) ? argv[5] : "output_b.pdf";
    const std::string out_regions    = (argc > 6) ? argv[6] : "";

    pdf_reader::PDFReader reader1, reader2;
    if (!reader1.load(pdf1_path)) { std::print("Error: {}\n", pdf1_path); return 1; }
    if (!reader2.load(pdf2_path)) { std::print("Error: {}\n", pdf2_path); return 1; }

    int nA = reader1.getNumPages();
    int nB = reader2.getNumPages();
    std::print("PDF A: {} pages | PDF B: {} pages\n", nA, nB);

    std::vector<cv::Mat> pagesA(nA), pagesB(nB);
    std::vector<cv::Mat> thumbsA(nA), thumbsB(nB);
    std::vector<double>  arsA(nA), arsB(nB);

    std::print("\nRendering PDF A...\n");
    for (int i = 0; i < nA; i++) {
        pagesA[i] = reader1.renderPageMat(i, CFG.dpi);
        if (pagesA[i].empty()) { std::print("Error PDF A - page {}\n", i); return 1; }
        cv::resize(pagesA[i], thumbsA[i], {CFG.thumbSize, CFG.thumbSize});
        arsA[i] = (double)pagesA[i].cols / pagesA[i].rows;
        std::print("  PDF A - page {} OK\n", i);
    }

    std::print("\nRendering PDF B...\n");
    for (int i = 0; i < nB; i++) {
        pagesB[i] = reader2.renderPageMat(i, CFG.dpi);
        if (pagesB[i].empty()) { std::print("Error PDF B - page {}\n", i); return 1; }
        cv::resize(pagesB[i], thumbsB[i], {CFG.thumbSize, CFG.thumbSize});
        arsB[i] = (double)pagesB[i].cols / pagesB[i].rows;
        std::print("  PDF B - page {} OK\n", i);
    }

    std::print("\nMatching pages...\n");
    auto pairs = matchPageSequence(thumbsA, arsA, thumbsB, arsB);

    std::print("Matching result ({} entires):\n", pairs.size());
    for (size_t i = 0; i < pairs.size(); i++) {
        const auto& p = pairs[i];
        std::string sa = p.idxA >= 0 ? std::to_string(p.idxA) : "—";
        std::string sb = p.idxB >= 0 ? std::to_string(p.idxB) : "—";
        std::print("  [{}] A={} B={} score={:.3f}\n", i, sa, sb, p.score);
    }

    std::vector<OutPage> pagesComparison, pagesOutA, pagesOutB;
    std::vector<DiffRegion> regions;
    std::filesystem::path regionDir;
    if (!out_regions.empty()) {
        regionDir = std::filesystem::path(out_regions).parent_path() / "regions";
        std::filesystem::create_directories(regionDir);
    }

    for (const auto& [ia, ib, score] : pairs) {
        int outputPage = static_cast<int>(pagesComparison.size()) + 1;
        if (ia >= 0 && ib >= 0) {
            pdf_reader::PageSize psA = reader1.getPageSize(ia);
            pdf_reader::PageSize psB = reader2.getPageSize(ib);

            std::vector<cv::Rect> pageRegions;
            cv::Mat alignedB;
            bool wholePage = false;
            pagesComparison.push_back({comparePages(pagesA[ia], pagesB[ib],
                out_regions.empty() ? nullptr : &pageRegions,
                out_regions.empty() ? nullptr : &alignedB,
                out_regions.empty() ? nullptr : &wholePage), psB.width, psB.height});
            pagesOutA.push_back({pagesA[ia].clone(), psA.width, psA.height});
            pagesOutB.push_back({pagesB[ib].clone(), psB.width, psB.height});

            for (const auto& box : pageRegions) {
                std::string name = std::to_string(regions.size() + 1);
                std::string pairImage = "regions/" + name + "_pair.png";
                if (!writeRegionPair(regionDir / (name + "_pair.png"), pagesA[ia],
                                     alignedB, box, wholePage)) {
                    std::print("Error writing region images\n");
                    return 1;
                }
                regions.push_back({ia + 1, ib + 1, outputPage,
                    wholePage ? "changed_page" : "changed_region", pairImage, box});
            }

        } else if (ib >= 0) {
            pdf_reader::PageSize psB = reader2.getPageSize(ib);
            int w = pagesB[ib].cols, h = pagesB[ib].rows;

            cv::Mat comp = pagesB[ib].clone();
            draw_cloud_rect(comp, cv::Rect(8, 8, w-16, h-16), {0, 165, 0}, 3);
            draw_centered_text(comp, "ADDED", {0, 128, 0});

            pagesComparison.push_back({comp, psB.width, psB.height});
            pagesOutA.push_back({make_notice_page(w, h, "THIS PAGE DOES NOT EXIST HERE", {0,128,0}), psB.width, psB.height});
            pagesOutB.push_back({pagesB[ib].clone(), psB.width, psB.height});
            if (!out_regions.empty()) regions.push_back({0, ib + 1, outputPage,
                "added_page", "", {0, 0, w, h}});

        } else {
            pdf_reader::PageSize psA = reader1.getPageSize(ia);
            int w = pagesA[ia].cols, h = pagesA[ia].rows;

            cv::Mat removed = pagesA[ia].clone();
            draw_cloud_rect(removed, cv::Rect(8, 8, w-16, h-16), {0, 0, 255}, 3);
            draw_centered_text(removed, "REMOVED", {0, 0, 200});
            pagesComparison.push_back({removed, psA.width, psA.height});
            pagesOutA.push_back({pagesA[ia].clone(), psA.width, psA.height});
            pagesOutB.push_back({make_notice_page(w, h, "THIS PAGE DOES NOT EXIST HERE", {0,0,200}), psA.width, psA.height});
            if (!out_regions.empty()) regions.push_back({ia + 1, 0, outputPage,
                "removed_page", "", {0, 0, w, h}});
        }
    }

    std::print("\n--- Generating {} ---\n", out_comparison);
    if (!writePDF(out_comparison, pagesComparison)) { std::print("Error\n"); return 1; }

    std::print("\n--- Generating {} ---\n", out_a);
    if (!writePDF(out_a, pagesOutA))       { std::print("Error\n"); return 1; }

    std::print("\n--- Generating {} ---\n", out_b);
    if (!writePDF(out_b, pagesOutB))       { std::print("Error\n"); return 1; }

    if (!out_regions.empty() && !writeRegionManifest(out_regions, regions)) {
        std::print("Error writing region metadata\n");
        return 1;
    }

    std::print("\nCompleted successfully:\n  {}\n  {}\n  {}\n", out_comparison, out_a, out_b);
    return 0;
}
