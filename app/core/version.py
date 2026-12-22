from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version('sentry')
except PackageNotFoundError:
    __version__ = '0.0.0+unknown'

if __name__ == '__main__':
    print(__version__)
