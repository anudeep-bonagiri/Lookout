FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY schema.sql .
# Only the published results; the raw datasets and model cache stay out of the image.
COPY eval/results ./eval/results
RUN mkdir -p /data
ENV DATABASE_URL=sqlite+aiosqlite:////data/scamshield.db
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
