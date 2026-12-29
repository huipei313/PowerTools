"""校验 YAML/JSON 病例。用法：python tools/validate_cases.py [文件或目录 ...]（默认 cases/）"""

import argparse
import json
import sys
from pathlib import Path

import miniyaml
from case_rules import ROOT, validate

SUFFIXES = (".yaml", ".yml", ".json")


def load_case(path):
    text = path.read_text(encoding="utf-8")
    return json.loads(text) if path.suffix == ".json" else miniyaml.parse(text)


def find_files(targets):
    files = []
    for target in targets:
        if target.is_dir():
            files += sorted(p for p in target.iterdir() if p.suffix in SUFFIXES and p.name != "schema.json")
        else:
            files.append(target)
    return files


def check_files(files):
    """返回 [(路径, 病例或 None, 问题列表)]，并检查跨文件 id 重复。"""
    results = []
    owners = {}
    for path in files:
        try:
            case = load_case(path)
        except (OSError, ValueError, RecursionError) as error:
            results.append((path, None, [("", f"无法读取或解析：{error}")]))
            continue
        issues = validate(case)
        case_id = case.get("id") if isinstance(case, dict) else None
        if isinstance(case_id, str):
            if case_id in owners:
                issues.append(("id", f"与 {owners[case_id].name} 的病例 id 重复"))
            owners.setdefault(case_id, path)
        results.append((path, case, issues))
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description="校验 DebugER 病例")
    parser.add_argument("targets", nargs="*", type=Path, default=[ROOT / "cases"], help="病例文件或目录")
    args = parser.parse_args(argv)

    results = check_files(find_files(args.targets))
    if not results:
        print("没有找到病例文件")
        return 1
    failed = 0
    for path, case, issues in results:
        if issues:
            failed += 1
            print(f"[失败] {path.name}")
            for where, message in issues:
                print(f"    {where or '(文件)'}: {message}")
        else:
            print(f"[通过] {path.name}  {case['id']}《{case['title']}》")
    print(f"共 {len(results)} 个病例，通过 {len(results) - failed}，失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
