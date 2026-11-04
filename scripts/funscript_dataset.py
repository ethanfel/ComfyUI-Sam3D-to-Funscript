"""Build, encrypt, decrypt or publish funscript snapshots without restarting ComfyUI."""
import argparse
import getpass
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sam3d_funscript.public_dataset import build_dataset, publish_dataset, validate_snapshot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    build = commands.add_parser('build', help='Read saved Main results into a new local snapshot; no network or GPU work')
    build.add_argument('--store', required=True, type=Path, help='ComfyUI output/sam3d_funscript directory')
    build.add_argument('--output', required=True, type=Path, help='New public dataset directory')
    build.add_argument('--folder', action='append', help='Registered folder ID; repeat or omit for all registered folders')
    build.add_argument('--category', help='One main category and all its subfolders')
    build.add_argument('--approved-only', action='store_true')
    build.add_argument('--use-folder-approval', action='store_true', default=True, help='Preserve saved approval status (already the default)')
    build.add_argument('--min-quality', type=int, default=0)
    check = commands.add_parser('check', help='Verify a local snapshot before upload')
    check.add_argument('directory', type=Path)
    publish = commands.add_parser('publish', help='Create/update a PUBLIC Hugging Face dataset using your HF login or HF_TOKEN')
    publish.add_argument('directory', type=Path)
    publish.add_argument('--repo', required=True, help='Hugging Face account/dataset-name')
    encrypt = commands.add_parser('encrypt', help='Encrypt a snapshot into a NEW directory; prompts for a key; no upload')
    encrypt.add_argument('directory', type=Path)
    encrypt.add_argument('--output', required=True, type=Path)
    decrypt = commands.add_parser('decrypt', help='Decrypt and verify a downloaded bundle; prompts for a key')
    decrypt.add_argument('bundle', type=Path)
    decrypt.add_argument('--output', required=True, type=Path)
    decrypt.add_argument('--repo', help='Dataset to fetch earlier bundles required by an incremental snapshot')
    decrypt.add_argument('--revision', help='Pinned commit of the uploaded snapshot (required with --repo)')
    decrypt.add_argument('--video-index', type=Path, help='Downloaded encrypted video index containing the latest name and categories')
    decrypt.add_argument('--source-name', help='Choose a location when several index entries share one video bundle')
    encrypted_publish = commands.add_parser('publish-encrypted', help='Upload only an already encrypted snapshot')
    encrypted_publish.add_argument('directory', type=Path)
    encrypted_publish.add_argument('--repo', required=True)
    commands.add_parser('demo-encryption', help='Simulate with synthetic files only; no user datasets, credentials or network')
    args = parser.parse_args()
    if args.command == 'build':
        result = build_dataset(args.store, args.output, folders=args.folder, approved_only=args.approved_only, min_quality=args.min_quality,
                               use_folder_approval=args.use_folder_approval, category=args.category)
        report_path = args.output.with_name(args.output.name + '.local-report.json')
        report_path.parent.mkdir(parents=True, exist_ok=True)
        with report_path.open('x', encoding='utf-8') as out:
            json.dump(result, out, indent=2)
        summary = {key: value for key, value in result.items() if key != 'skipped'}
        summary.update(dataset=str(args.output) if result['videos'] else None, local_report=str(report_path))
        print(json.dumps(summary, indent=2))
    elif args.command == 'check':
        manifest = validate_snapshot(args.directory)
        print(json.dumps({key: manifest[key] for key in ('schema', 'license', 'videos', 'variants', 'scripts')}, indent=2))
    elif args.command == 'encrypt':
        from sam3d_funscript.encrypted_dataset import encrypt_snapshot
        key = getpass.getpass('Encryption key: ')
        if key != getpass.getpass('Confirm key: '):
            parser.error('Keys do not match.')
        print(json.dumps(encrypt_snapshot(args.directory, args.output, key), indent=2))
    elif args.command == 'decrypt':
        from sam3d_funscript.encrypted_dataset import decrypt_snapshot
        if bool(args.repo) != bool(args.revision): parser.error('Use --repo and --revision together.')
        read_base = None
        if args.repo:
            from huggingface_hub import hf_hub_download
            os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
            def read_base(name):
                return hf_hub_download(args.repo, name, repo_type='dataset', revision=args.revision, endpoint='https://huggingface.co')
        key = getpass.getpass('Encryption key: ')
        if args.video_index:
            from sam3d_funscript.encrypted_videos import read_index, decrypt_video
            entries = [row for row in read_index(args.video_index, key)['files'] if Path(row['bundle']).name == args.bundle.name
                       and (not args.source_name or row['metadata'].get('source_name') == args.source_name)]
            if len(entries) != 1:
                parser.error('Choose a matching video bundle and use --source-name if it has several locations.')
            manifest = decrypt_video(args.bundle, args.output, key, index_entry=entries[0])
        else:
            if args.source_name: parser.error('--source-name requires --video-index')
            manifest = decrypt_snapshot(args.bundle, args.output, key, read_base=read_base)
        print(json.dumps({key: manifest[key] for key in ('schema', 'videos', 'variants', 'scripts', 'video_files', 'file', 'bytes', 'kind', 'source_name') if key in manifest}, indent=2))
    elif args.command == 'demo-encryption':
        from sam3d_funscript.encryption_demo import run_demo
        print(json.dumps(run_demo(), indent=2))
    else:
        os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
        if args.command == 'publish-encrypted':
            from sam3d_funscript.encrypted_dataset import publish_encrypted_dataset
            result = publish_encrypted_dataset(args.directory, args.repo)
        else:
            result = publish_dataset(args.directory, args.repo)
        print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
