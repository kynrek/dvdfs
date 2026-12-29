libdvdfast.so: fast.c
	$(CC) -O2 -shared -fPIC -o $@ $< -lm
test: libdvdfast.so
	python3 tests/test_dvdfs.py
clean:
	rm -rf libdvdfast.so __pycache__
.PHONY: test clean
