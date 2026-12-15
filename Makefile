.PHONY: install lint typecheck security-scan test eval run-web run-a2a docker-build clean

install:
	uv sync --extra dev

lint:
	ruff check study_coach mcp_server tests
	ruff format --check study_coach mcp_server tests

typecheck:
	mypy study_coach mcp_server

security-scan:
	bandit -r study_coach mcp_server -ll
	pip-audit || true

test:
	pytest tests/unit

eval:
	pytest tests/evals

adk-eval:
	adk eval study_coach tests/evals/study_coach.evalset.json

run-web:
	adk web .

run-a2a:
	uvicorn study_coach.a2a_server:a2a_app --host 0.0.0.0 --port 8001

docker-build:
	docker build -t study-coach-agent:local .

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache data/*.db
