FROM apache/airflow:3.4.0-python3.12

USER root
RUN install -d -m 0755 -o airflow -g 0 /opt/tourism/venvs \
    && install -d -m 0750 -o airflow -g 0 /opt/tourism/artifacts/dbt \
    && install -d -m 0750 -o airflow -g 0 /opt/tourism/refresh \
    && install -d -m 0750 -o airflow -g 0 /opt/tourism/lake \
    && install -d -m 0700 -o airflow -g 0 /opt/airflow/auth/private

WORKDIR /opt/tourism
COPY requirements.txt requirements-bootstrap.txt requirements-dbt.txt requirements-storage.txt ./
COPY airflow/requirements-security.txt ./requirements-airflow-security.txt

USER airflow
# Replace only the reviewed security pins and retain the other upstream constraints.
RUN awk -F '==' 'FNR == NR { if (NF == 2) patched[tolower($1)] = 1; next } !(tolower($1) in patched)' \
        requirements-airflow-security.txt "${HOME}/constraints.txt" > /tmp/tourism-airflow-constraints.txt \
    && python -m pip install --no-cache-dir --constraint /tmp/tourism-airflow-constraints.txt \
        "apache-airflow==${AIRFLOW_VERSION}" -r requirements-airflow-security.txt \
    && python -m pip check \
    && rm /tmp/tourism-airflow-constraints.txt

RUN unset PIP_USER \
    && python -c 'import sys, airflow, psycopg2; assert sys.version_info[:2] == (3, 12) and airflow.__version__ == "3.4.0"' \
    && python -m venv /opt/tourism/venvs/pipeline \
    && /opt/tourism/venvs/pipeline/bin/python -m pip install --no-cache-dir --upgrade -r requirements-bootstrap.txt \
    && /opt/tourism/venvs/pipeline/bin/python -m pip install --no-cache-dir -r requirements.txt \
    && /opt/tourism/venvs/pipeline/bin/python -m pip check \
    && python -m venv /opt/tourism/venvs/dbt \
    && /opt/tourism/venvs/dbt/bin/python -m pip install --no-cache-dir --upgrade -r requirements-bootstrap.txt \
    && /opt/tourism/venvs/dbt/bin/python -m pip install --no-cache-dir -r requirements-dbt.txt dbt-core==1.11.17 \
    && /opt/tourism/venvs/dbt/bin/python -m pip check \
    && python -m venv /opt/tourism/venvs/storage \
    && /opt/tourism/venvs/storage/bin/python -m pip install --no-cache-dir --upgrade -r requirements-bootstrap.txt \
    && /opt/tourism/venvs/storage/bin/python -m pip install --no-cache-dir -r requirements-storage.txt \
    && /opt/tourism/venvs/storage/bin/python -m pip check

COPY config/ ./config/
COPY src/ ./src/
COPY dbt/ ./dbt/
COPY sql/verification/airflow_snapshot.sql ./sql/verification/airflow_snapshot.sql
COPY airflow/dags/ /opt/airflow/dags/
COPY airflow/scripts/init_auth.py /opt/airflow/scripts/init_auth.py
COPY airflow/tests/ /opt/airflow/tests/
