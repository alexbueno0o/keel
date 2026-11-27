FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY keel keel
COPY forecast forecast
COPY delivery delivery
RUN pip install --no-cache-dir ".[postgres,mysql]" && mkdir /data

ENV KEEL_DATABASE_URL=sqlite:////data/keel.db
EXPOSE 8000
CMD ["keel", "serve", "--host", "0.0.0.0"]
