FROM python:3.13.7-slim

WORKDIR /test
COPY tests/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir --requirement requirements.txt
COPY tests/integration.py ./integration.py

ENTRYPOINT ["python", "/test/integration.py"]

