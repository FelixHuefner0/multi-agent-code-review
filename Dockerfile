FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    REVIEW_STATIC_ONLY=1

WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 10001 review \
    && install -d -o review -g review /app/.adk /app/code_review/.adk

COPY code_review/ code_review/
COPY observability/ observability/

USER review
EXPOSE 8000
CMD ["adk", "web", "--host", "0.0.0.0", "--port", "8000", "--no-reload", "."]
