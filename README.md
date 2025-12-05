# CPBL Retrosheet Converter

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)

Convert CPBL (Chinese Professional Baseball League) live_log data to Retrosheet EVE format for sabermetric analysis.

## Features

- Convert CPBL game data to standardized Retrosheet format
- Process live game logs and box scores
- Generate EVE files compatible with Retrosheet tools
- Command-line interface for easy batch processing
- Comprehensive player and team mapping system

## Installation

```bash
pip install -e .
```

## Usage

### Convert single game
```bash
cpbl-eve --input data/live_log/2025/game_0001.json --output output/CPBL2025_0001.EVE
```

### Convert multiple games
```bash
cpbl-eve --input data/live_log/2025/ --output output/ --batch
```

### Update player mappings
```bash
cpbl-mapping --update data/content_mapping.csv
```

## Project Structure

```
├── src/cpbl_retrosheet/     # Main package
│   ├── cli.py              # Command-line interface
│   ├── converter.py        # Core conversion logic
│   ├── event_builder.py    # Event parsing and building
│   ├── models.py           # Data models
│   ├── rules.py            # Conversion rules and logic
│   └── mapping_manager.py  # Player/team mapping utilities
├── data/                   # Data files
│   ├── live_log/           # Raw CPBL game logs
│   ├── boxscores/          # Processed box scores
│   └── content_mapping.csv # Player/team mappings
├── output/                 # Generated EVE files
├── golden/                 # Test reference files
└── scripts/                # Utility scripts
```

## Dependencies

- Python 3.10+
- OpenAI API (for certain conversion features)
- Chadwick tools (for validation and processing)

## License

This project is licensed under the MIT License - see the LICENSE file for details.

## Contributing

1. Fork the repository
2. Create a feature branch
3. Make your changes
4. Add tests if applicable
5. Submit a pull request

## Acknowledgments

- CPBL for providing game data
- Retrosheet for the standardized baseball data format
- Chadwick for baseball data processing tools
