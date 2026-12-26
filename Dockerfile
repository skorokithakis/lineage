FROM python:3.15.3
ENV PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends swig libssl-dev dpkg-dev && rm -rf /var/lib/apt/lists/*

# Install uv.
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv

# Copy dependency files.
ADD pyproject.toml /code/
ADD uv.lock* /code/
WORKDIR /code

# Install dependencies at system level.
RUN uv export --format requirements.txt -o requirements.txt
RUN uv pip install --system -r requirements.txt

COPY . /code/
RUN /code/manage.py collectstatic --noinput

# Set after collectstatic, which runs without production secrets. Every process
# in the deployed image (web, predeploy, `dokku run`) is then in production mode,
# so a missing database configuration fails loudly instead of writing into the
# image. Compose overrides this for local development.
ENV PRODUCTION=1
