FROM python:3.11-slim
WORKDIR /app
COPY . .

RUN pip install --no-cache-dir --upgrade pip==26.3.1 setuptools==84.2.1
RUN pip install --no-cache-dir -r requirements.txt

COPY ./docker/inbuilt/entrypoint.sh .
RUN chmod +x ./entrypoint.sh

CMD ["./entrypoint.sh"]
