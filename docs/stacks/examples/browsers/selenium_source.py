"""Selenium (Python): the page source after the browser ran its scripts goes to scrape-ai.

    from selenium import webdriver
    driver = webdriver.Chrome()
    driver.get("https://shop.example.com/journal/winter-running.html")
    row = parse_current_page(driver, "news_article")

Needs selenium and scrape_ai_client.py on the import path.
"""
from scrape_ai_client import Client, record

ai = Client()


def parse_current_page(driver, page_type):
    """The rendered DOM of the driver's current page, read by scrape-ai. -> one record (scrape_ai_client.record)."""
    html, url = driver.page_source, driver.current_url
    return record(ai.parse(html, url, page_type), url)
