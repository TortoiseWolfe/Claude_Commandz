# The lane board page: static files served by server.py (Python's web server plus a Host-header check).
# The data folder is mounted read-only at /srv/data at run time.
FROM python:3.12-slim
COPY site /srv
COPY server.py /app/server.py
EXPOSE 8080
USER nobody
CMD ["python", "/app/server.py", "/srv", "8080"]
