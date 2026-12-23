.PHONY: docker-image test lint deploy-local

docker-image:
	docker build . --file Dockerfile --tag markusressel/esphome-deployment:latest

test:
	pytest

# Checks the code and the workflows for typical mistakes (needs uv)
lint:
	uvx ruff@0.17.8 check .
	uvx --from actionlint-py==1.7.12.25 actionlint
	uvx zizmor@1.33.1 --offline --quiet .github

deploy-local:
	cp -a esphome_deployment/* ../esphome-configs/esphome-deployment/esphome_deployment/
	cd ../esphome-configs/esphome-deployment && poetry install