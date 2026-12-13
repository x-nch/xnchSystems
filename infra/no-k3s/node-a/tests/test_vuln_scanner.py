"""
Vulnerability scanner test module.
"""
import pytest
from models.security-node-a.vuln_scanner import VulnerabilityScanner

@pytest.mark.asyncio
async def test_vuln_scan():
    scanner = VulnerabilityScanner()
    result = await scanner.scan_port("example.com", 80)
    assert result['success'] is True
