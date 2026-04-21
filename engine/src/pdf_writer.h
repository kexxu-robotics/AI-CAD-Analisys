#pragma once
#include <string>
#include <vector>
#include <memory>

namespace pdf_writer {
    struct PDFPageConfig {
        double width = 595.0;
        double height = 842.0;
        double margin = 50.0;
    };
    
    class PDFWriter {
    public:
        PDFWriter();
        ~PDFWriter();
        
        bool beginDocument(const std::string& filename, const PDFPageConfig& config = PDFPageConfig{});
        void addImage(const std::string& image_path, double x, double y, double width_pts, double height_pts, int img_width_px, int img_height_px);
        void newPage(double width, double height);
        bool endDocument();
        
    private:
        struct Impl;
        std::unique_ptr<Impl> pImpl;
    };
}
