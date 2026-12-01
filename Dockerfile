FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    DISPLAY=:99 \
    NETA_DOCKER=1

# Chrome + pantalla virtual (Xvfb)
RUN apt-get update && apt-get install -y --no-install-recommends \
          wget gnupg ca-certificates xvfb xauth fonts-liberation ffmpeg \
    && wget -q -O - https://dl.google.com/linux/linux_signing_key.pub \
        | gpg --dearmor -o /usr/share/keyrings/google.gpg \
    && echo "deb [arch=amd64 signed-by=/usr/share/keyrings/google.gpg] http://dl.google.com/linux/chrome/deb/ stable main" \
        > /etc/apt/sources.list.d/google-chrome.list \
    && apt-get update && apt-get install -y --no-install-recommends google-chrome-stable \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 5000

CMD ["sh", "-c", "Xvfb :99 -screen 0 1920x1080x24 -nolisten tcp & sleep 2 && exec python app.py"]