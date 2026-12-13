import pytest
from models.security-node-a.scraping_service import StealthScraper

@pytest.mark.asyncio
async def test_scrape_basic():
    scraper = StealthScraper()
    content = await scraper.scrape_with_stealth("https://example.com")
    assert content is not None
    assert "Example Domain" in content
