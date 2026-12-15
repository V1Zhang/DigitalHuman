import argparse
import logging
from pathlib import Path

from aiohttp import web

from .http import create_app
from .model import FluxPortraitGenerator


def main():
    parser = argparse.ArgumentParser(description="Local FLUX.2 portrait worker")
    parser.add_argument("--socket", required=True, type=Path)
    parser.add_argument("--model-path", required=True, type=Path)
    parser.add_argument("--release-after-generate", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    generator = FluxPortraitGenerator(args.model_path, keep_loaded=not args.release_after_generate)
    web.run_app(create_app(generator), path=str(args.socket), print=None, access_log=None)


if __name__ == "__main__":
    main()
