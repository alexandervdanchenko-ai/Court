"""Default stable source. Future dedicated test packaging must set this at build time.

There is deliberately no environment, command-line or user-settings override.
No test executable may be built until the isolation preflight is replaced with
reviewed native integration evidence.
"""
PERSONAL_TEST_BUILD = False
