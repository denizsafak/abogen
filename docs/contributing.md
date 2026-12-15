# Contributing to Abogen

We welcome contributions to Abogen!

## How to Contribute

1. Fork the repository
2. Create a branch for your feature
3. Make your changes
4. Write tests
5. Submit a pull request

## Code Standards

- Follow PEP 8 for Python
- Use TypeScript for JavaScript
- Type hints required for new Python code
- Document complex logic with comments

## Plugin Architecture

When contributing TTS engines, implement the **Plugin Architecture** contract.

See the [Developer Guide](developer-guide.md) and the
[TTS Plugin Architecture](tts-plugin-architecture.md) for:
- Required exports (`PLUGIN_MANIFEST`, `MODEL_REQUIREMENTS`, `create_engine`)
- Engine / EngineSession contracts
- Capability interfaces (`VoiceLister`, `PreviewGenerator`, etc.)
- Plugin creation and validation details

## Testing

```bash
# All tests
pytest

# Contract tests (architectural compliance)
pytest tests/contracts/

# Behavioral regression tests
pytest tests/test_behavioral_regression.py

# Frontend tests, typecheck and build
cd frontend && npm test && npm run typecheck && npm run build
```

## Documentation

- Update relevant docs in `docs/` when changing architecture or APIs
- Add docstrings to all public functions/classes
- Follow existing documentation style

## Pull Request Checklist

- [ ] Tests pass (`pytest`)
- [ ] Code follows style guide (`ruff check`, `ruff format`)
- [ ] Documentation updated
- [ ] No legacy architecture references (`TTSBackend`, `register_backend`, `TTSBackendRegistry`)
- [ ] Uses new Plugin Architecture patterns

## Settings and licenses (read before changing either)

- Settings are defined **once** in `SETTINGS_REGISTRY`
  (`abogen/domain/settings_core.py`) and rendered everywhere through the
  shared frontend store and `SettingsField`. Never copy a setting title,
  description, option list or default into a page or component. See
  [settings-single-source.md](settings-single-source.md).
- Before adding or changing any engine, model, API provider, voice,
  font, dataset or dependency, follow the mandatory license procedure in
  [licensing-and-terms.md](licensing-and-terms.md): verify the current
  official terms, record them in its table, implement any required
  acceptance/attribution measures, and do not add components whose terms
  do not allow our use.
