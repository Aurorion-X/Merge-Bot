FROM python:3.10-slim

WORKDIR /app

# Install system dependencies including ffmpeg
RUN apt-get update && apt-get install -y \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Create directories in /usr for temp and sessions as requested
RUN mkdir -p /usr/temp /usr/sessions

CMD ["python", "video_merger_bot.py"]