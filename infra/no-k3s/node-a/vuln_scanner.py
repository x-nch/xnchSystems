"""
AI-assisted vulnerability scanner.
"""
import subprocess
import json
import asyncio
from typing import List, Dict, Optional

class VulnerabilityScanner:
    def __init__(self):
        self.nmap_path = 'nmap'

    async def scan_port(self, target: str, port: int, timeout: int = 30) -> Dict:
        """Scan single port."""
        try:
            cmd = [
                self.nmap_path,
                '-p', f'{port}',
                '--script', f'script={port},vuln',
                '-T4',
                '-oN', '-',
                target,
                '--max-retries', '3',
            ]

            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout
            )

            return {
                'target': target,
                'port': port,
                'scan_output': result.stdout,
                'success': result.returncode == 0
            }
        except Exception as e:
            return {
                'target': target,
                'port': port,
                'error': str(e),
                'success': False
            }

    def analyze_vulns(self, findings: List[Dict]) -> str:
        """Analyze findings with AI."""
        analysis = f"Found {len(findings)} potential vulnerabilities:\n\n"
        for vuln in findings[:5]:
            analysis += f"Port {vuln.get('port')}:\n{vuln.get('scan_output', '')}\n\n"
        return analysis
