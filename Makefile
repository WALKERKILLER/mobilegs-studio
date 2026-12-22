PYTHON ?= .venv/bin/python
.PHONY: api worker admin test check gates mobile-test admin-build
api:
	$(PYTHON) -m uvicorn server.api:app --port 8000 --no-access-log
worker:
	$(PYTHON) -m uvicorn worker.api:app --port 9000 --no-access-log
admin:
	npm run dev --prefix admin
admin-build:
	npm run build --prefix admin
mobile-test:
	cd mobile && flutter analyze --no-pub && flutter test --no-pub && node --test 'test/*.test.cjs'
test:
	$(PYTHON) -m pytest -q tests
gates:
	node scripts/run-gates.mjs
check: gates test admin-build mobile-test
