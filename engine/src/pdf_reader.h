#pragma once
#include <string>
#include <memory>

#include <opencv2/opencv.hpp>

namespace pdf_reader {
    struct PageSize { double width; double height; };

    class PDFReader {
    public:
        PDFReader();
        ~PDFReader();

        bool load(const std::string& filename);
        void close();
        int getNumPages() const;
        cv::Mat renderPageMat(int page_num, int dpi = 500);
        PageSize getPageSize(int page_num) const;

    private:
        struct Impl;
        std::unique_ptr<Impl> pImpl;
    };
}

