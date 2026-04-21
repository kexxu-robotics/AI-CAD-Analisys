#include "pdf_writer.h"

#include <PDFWriter/PDFWriter.h>
#include <PDFWriter/PDFPage.h>
#include <PDFWriter/PageContentContext.h>
#include <PDFWriter/PDFUsedFont.h>

namespace pdf_writer {

    struct PDFWriter::Impl {
        ::PDFWriter         writer;
        PDFPageConfig       config;

        PDFPage*            currentPage    = nullptr;
        PageContentContext* currentContext = nullptr;
        PDFUsedFont*        font           = nullptr;

        void flushCurrentPage() {
            if (currentContext) {
                writer.EndPageContentContext(currentContext);
                currentContext = nullptr;
            }
            if (currentPage) {
                writer.WritePage(currentPage);
                delete currentPage;
                currentPage = nullptr;
            }
        }

        PageContentContext* openNewPage(double width, double height) {
            flushCurrentPage();

            currentPage = new PDFPage();
            currentPage->SetMediaBox(PDFRectangle(0, 0, width, height));
            currentContext = writer.StartPageContentContext(currentPage);
            return currentContext;
        }
    };

    PDFWriter::PDFWriter()  : pImpl(std::make_unique<Impl>()) {}
    PDFWriter::~PDFWriter() { /* endDocument() should have been called */ }

    bool PDFWriter::beginDocument(const std::string& filename, const PDFPageConfig& config) {
        pImpl->config = config;

        PDFCreationSettings settings(true, true);

        auto status = pImpl->writer.StartPDF(
            filename,
            ePDFVersion17,
            LogConfiguration::DefaultLogConfiguration(),
            settings
        );

        if (status != PDFHummus::eSuccess)
            return false;

        pImpl->openNewPage(config.width, config.height);
        return true;
    }

    void PDFWriter::newPage(double width, double height) {
        pImpl->openNewPage(width, height);
    }

    void PDFWriter::addImage(const std::string& image_path, double x, double y, double width_pts, double height_pts, int img_width_px, int img_height_px) {
        PageContentContext* ctx = pImpl->currentContext;
        if (!ctx) return;

        double scaleX = width_pts  / static_cast<double>(img_width_px);
        double scaleY = height_pts / static_cast<double>(img_height_px);

        AbstractContentContext::ImageOptions img_opts;

        img_opts.transformationMethod = AbstractContentContext::eMatrix;

        img_opts.matrix[0] = scaleX;
        img_opts.matrix[1] = 0;
        img_opts.matrix[2] = 0;
        img_opts.matrix[3] = scaleY;
        img_opts.matrix[4] = x;
        img_opts.matrix[5] = y;

        ctx->DrawImage(0, 0, image_path, img_opts);
    }

    bool PDFWriter::endDocument() {
        pImpl->flushCurrentPage();

        auto status = pImpl->writer.EndPDF();
        return status == PDFHummus::eSuccess;
    }

}
