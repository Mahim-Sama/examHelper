# ExamHelper backend image.
# The same image runs on Linux, on Windows (via Docker Desktop) and on the server.
FROM python:3.11-slim

# System tools:
#   tesseract-ocr          OCR for photos of notes
#   pandoc + texlive-*     Markdown -> PDF for recaps (xelatex engine)
#   lmodern                Default font used by pandoc's LaTeX template
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr \
        pandoc \
        texlive-xetex \
        texlive-latex-recommended \
        texlive-fonts-recommended \
        lmodern \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python packages first so Docker can cache this layer:
# it only re-runs when requirements.txt changes, not on every code edit.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Default: the HTTP API on port 8000. The CLI is still available with
#   docker compose run --rm examhelper python main.py
EXPOSE 8000
CMD ["uvicorn", "src.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
