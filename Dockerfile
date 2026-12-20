# Copyright (c) 2026 realdevnullius (https://github.com/realdevnullius/google-cant-read-google)
# SPDX-License-Identifier: SUL-1.0
FROM mcr.microsoft.com/playwright/python:v1.50.0-noble
WORKDIR /app
COPY extract_shares.py web_app.py bookmarklet.js ./
USER pwuser
ENV PORT=8080 HOST=0.0.0.0 PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["python", "web_app.py"]
