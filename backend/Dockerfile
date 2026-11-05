# Use an official Python runtime as a parent image
FROM python:3.11-slim

# Set work directory
WORKDIR /app

# Install system dependencies
# libpq-dev and gcc are needed for psycopg2 (Postgres driver)
RUN apt-get update && apt-get install -y \
    libpq-dev \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# Install python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir psycopg2-binary uvicorn gunicorn

# Copy project files
COPY . .

# Expose port (default for App Service is 8000 or 80 usually, we use 8000)
EXPOSE 8000

# Run the application
# Use shell form to allow variable expansion if needed, but array form is safer.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
