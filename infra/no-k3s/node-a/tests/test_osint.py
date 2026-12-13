def test_whois_lookup():
    collector = OSINTCollector()
    result = collector.search_whois("example.com")
    assert result['success'] is True
    assert 'example.com' in result['whois']

@pytest.mark.asyncio
async def test_vuln_scan():
    scanner = VulnerabilityScanner()
    result = await scanner.scan_port("example.com", 80)
    assert result['success'] is True
