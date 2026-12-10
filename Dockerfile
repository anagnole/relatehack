FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY engine engine
COPY app app
COPY saves/sample saves/sample
COPY saves/gull_cove saves/gull_cove
COPY saves/saint_brannoc_abbey saves/saint_brannoc_abbey
COPY saves/flame_of_olympus saves/flame_of_olympus

ENV PUBLIC=1 HOST=0.0.0.0 PORT=8000 SAVES_DIR=/data/saves PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["python", "-m", "app.server"]
