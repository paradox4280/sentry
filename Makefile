VERSION=0.1.0
NAME=Sentry
TYPE:=--onefile --windowed
ASSETS=./assets

.PHONY: build clean

build:
	@uv run pyinstaller --clean --noupx $(TYPE) \
		--icon=$(ASSETS)/icon.ico --name $(NAME)-$(VERSION) \
		--add-data '$(ASSETS)/icon.png;./assets/' \
		app/main.py

clean:
	@echo "Cleaning"
	rm -rf build dist *.spec