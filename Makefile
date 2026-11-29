.PHONY: run build clean

run:
	python3 src/light_pdf.py

build:
	./packaging/build.sh

clean:
	rm -rf build dist
