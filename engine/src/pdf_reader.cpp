#include "pdf_reader.h"
#include <fpdfview.h>
#include <opencv2/opencv.hpp>
#include <print>
#include <memory>
#include <cmath>

namespace pdf_reader {

    struct PDFReader::Impl {
        FPDF_DOCUMENT document = nullptr;
        ~Impl() {
            if (document) FPDF_CloseDocument(document);
        }
    };

    PDFReader::PDFReader() : pImpl(std::make_unique<Impl>()) {
        static bool initialized = false;
        if (!initialized) {
            FPDF_InitLibrary();
            initialized = true;
        }
    }

    PDFReader::~PDFReader() = default;

    bool PDFReader::load(const std::string& filename) {
        pImpl->document = FPDF_LoadDocument(filename.c_str(), nullptr);
        if (!pImpl->document) {
            std::print("[PDFReader] Error loading: {}\n", filename);
            return false;
        }
        return true;
    }

    void PDFReader::close() {
        if (pImpl->document) {
            FPDF_CloseDocument(pImpl->document);
            pImpl->document = nullptr;
        }
    }

    int PDFReader::getNumPages() const {
        if (!pImpl->document) return 0;
        return FPDF_GetPageCount(pImpl->document);
    }

    PageSize PDFReader::getPageSize(int page_num) const {
        PageSize ps{595.0, 842.0};
        if (!pImpl->document) return ps;
        double w = 0, h = 0;
        FPDF_GetPageSizeByIndex(pImpl->document, page_num, &w, &h);
        ps.width  = w;
        ps.height = h;
        return ps;
    }

    cv::Mat PDFReader::renderPageMat(int page_num, int dpi) {
        if (!pImpl->document) return {};

        FPDF_PAGE page = FPDF_LoadPage(pImpl->document, page_num);
        if (!page) return {};

        int width  = static_cast<int>(std::ceil(FPDF_GetPageWidth(page) * dpi / 72.0));
        int height = static_cast<int>(std::ceil(FPDF_GetPageHeight(page) * dpi / 72.0));

        FPDF_BITMAP bitmap = FPDFBitmap_CreateEx(width, height, FPDFBitmap_BGRx, nullptr, 0);
        FPDFBitmap_FillRect(bitmap, 0, 0, width, height, 0xFFFFFFFF);

        FPDF_RenderPageBitmap(bitmap, page,
                              0, 0, width, height, 0,
                              FPDF_PRINTING             |
                              FPDF_ANNOT                |
                              FPDF_RENDER_NO_SMOOTHPATH |
                              FPDF_RENDER_NO_SMOOTHIMAGE);

        const uint8_t* buffer = reinterpret_cast<const uint8_t*>(FPDFBitmap_GetBuffer(bitmap));
        int stride = FPDFBitmap_GetStride(bitmap);

        cv::Mat bgra(height, width, CV_8UC4, (void*)buffer, stride);
        cv::Mat result;
        cv::cvtColor(bgra, result, cv::COLOR_BGRA2BGR);

        FPDFBitmap_Destroy(bitmap);
        FPDF_ClosePage(page);

        return result;
    }

}
