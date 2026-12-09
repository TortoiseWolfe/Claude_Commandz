# The lane board page: static files served by Python's built-in web server. The data folder is mounted read-only at run time.
FROM python:3.12-slim
COPY site /srv
EXPOSE 8080
USER nobody
CMD ["python", "-m", "http.server", "8080", "--bind", "0.0.0.0", "--directory", "/srv"]
