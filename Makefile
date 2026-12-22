TYPE:=--onefile --windowed

.PHONY: build test clean

build:
	@uv run python scripts/build.py $(TYPE)

test:
	@uv run pytest

clean:
	@echo "Cleaning"
	rm -rf build dist *.spec
