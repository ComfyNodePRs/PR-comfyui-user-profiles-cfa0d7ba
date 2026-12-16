# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.0.0](https://github.com/femanzo/comfyui-user-profiles/compare/comfyui-user-profiles-v1.0.0...comfyui-user-profiles-v2.0.0) (2026-12-16)


### ⚠ BREAKING CHANGES

* encrypted files use a new format that version 1 cannot read. Profiles from version 1 are migrated when they are opened.

### Features

* add automatic versioning with release-please ([724bc26](https://github.com/femanzo/comfyui-user-profiles/commit/724bc263e7a908ec917390b22254e27928d8075e))
* add folder browser for input/output folder selection ([caaf590](https://github.com/femanzo/comfyui-user-profiles/commit/caaf5909e461ab2ce060a9f95e9825db3833f741))
* rewrite profiles around encryption at rest ([8846de3](https://github.com/femanzo/comfyui-user-profiles/commit/8846de3dfddb95b23f49f96714e0a3a878f49f25))

## [1.0.0] - 2024-12-21

### Added
- Initial release
- User profile management with password protection
- Custom input/output folder support per profile
- AES-256 file encryption with progress feedback
- Manual encryption via Logout or Safe Exit buttons
- Native ComfyUI toolbar integration
- Atomic config file saves with automatic backup
