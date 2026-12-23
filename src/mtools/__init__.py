"""Modelica tools.

A regular package, so pytest marks ``mtools`` for assertion rewriting, not
``__main__`` and its siblings. PYTEST_DONT_REWRITE covers only this file: there is
nothing to rewrite here, and pytest would warn when a script imported it first.
"""
