"""extractAI: web pages in, JSON out.

    from extractai import ExtractAI

    ai = ExtractAI()                    # the service at http://127.0.0.1:8080
    page = ai.parse("https://shop.example.com/products/trail-runner")
    print(page.type, page["price"])
"""
from .client import ExtractAI, ExtractAIError, Page

__version__ = "1.0.0"
__all__ = ["ExtractAI", "ExtractAIError", "Page", "__version__"]
