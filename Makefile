.PHONY: install lint format test run docker-build docker-scan

install:
	python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt

lint:
	ruff check . && ruff format --check .

format:
	ruff format . && ruff check --fix .

test:
	pytest -q

# Runs against whatever cluster your ~/.kube/config points to.
run:
	ALLOWED_NAMESPACES=default,devops-agent uvicorn app.main:app --reload --port 8000

docker-build:
	docker build -t devops-agent:local .

docker-scan: docker-build
	trivy image --severity HIGH,CRITICAL --ignore-unfixed devops-agent:local
