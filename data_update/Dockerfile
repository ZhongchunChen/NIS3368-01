FROM mysql:8.4 AS mysql-client

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Asia/Shanghai
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 libncurses6 tzdata \
    && find /var/lib/apt/lists -type f -delete \
    && useradd --create-home --uid 10001 updater

COPY --from=mysql-client /usr/bin/mysql /usr/local/bin/mysql

WORKDIR /workspace
COPY data_update/requirements.lock /tmp/requirements.txt
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/academic-browsers
RUN pip install --no-cache-dir -r /tmp/requirements.txt
RUN python -m playwright install --with-deps --only-shell chromium \
    && find /var/lib/apt/lists -type f -delete
COPY data_update/ ./data_update/
COPY database/init_mysql.py database/import_micro.py database/import_bio.py database/import_rankings.py database/schema.sql ./database/
RUN mkdir -p /workspace/faculty_data && chown updater:updater /workspace/faculty_data

USER updater
ENTRYPOINT ["python", "-m", "data_update.update_database"]
CMD ["schedule", "--all"]
