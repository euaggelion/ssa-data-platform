# Python 3.12 : la version d'Ubuntu 24.04
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SSA_DATA_DIR=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY ssa ssa
RUN install -d -o 1000 -g 1000 /data
USER 1000:1000

FROM base AS tests
USER root
RUN pip install --no-cache-dir pytest
COPY tests tests
USER 1000:1000
CMD ["python", "-m", "pytest", "-p", "no:cacheprovider"]

FROM base AS app
ENTRYPOINT ["python", "-m", "ssa"]
CMD ["daily"]
