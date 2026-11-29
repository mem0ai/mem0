"""Code-linked memories backed by Mem0 OSS and Enola's code graph.

Install ``mem0ai[enola]`` to include the Enola executable and HTTP client.
Enola imports stay outside Mem0's default initialization path.
"""

from .adapter import CodeMemory, Enola, IntegrationError
from .http import HttpEnola

__all__ = ["CodeMemory", "Enola", "HttpEnola", "IntegrationError"]
