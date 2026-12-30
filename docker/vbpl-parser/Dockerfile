FROM debian:bookworm-slim

# antiword: legacy .doc text extraction (matches the worker's local parser);
# ocrmypdf + Vietnamese tesseract data: OCR for scanned, text-layer-less PDFs.
RUN apt-get update \
    && apt-get install -y --no-install-recommends antiword ocrmypdf tesseract-ocr tesseract-ocr-vie \
    && rm -rf /var/lib/apt/lists/*
