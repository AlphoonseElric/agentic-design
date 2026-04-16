"""
cache.py — Deprecated. Gemini Context Cache support removed in favor of Claude.

Plan A (A5): Migrated to Claude Opus/Sonnet which do not use the same context
caching mechanism as Gemini. The RepoCacheManager is no longer used.

If prompt caching becomes necessary for Claude models, it will be implemented
separately using the Anthropic SDK's prompt caching API.

This file is kept for backward compatibility and may be removed in v2.
"""

# Stub — do not use
pass
