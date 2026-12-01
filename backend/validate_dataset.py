import argparse
import json
from pathlib import Path

from backend.domain import Dataset


def main():
    parser = argparse.ArgumentParser(description='校验授权岗位数据及来源字段')
    parser.add_argument('dataset', type=Path)
    args = parser.parse_args()
    data = Dataset.model_validate_json(args.dataset.read_bytes())
    print(json.dumps({'mode': data.mode, 'total': len(data.jobs), 'coverage': data.coverage,
                      'collected_at': data.collected_at.isoformat()}, ensure_ascii=False))


if __name__ == '__main__':
    main()
