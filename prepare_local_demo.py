"""Создать отдельную копию notebook с локальным запуском двух игроков."""
import json
from pathlib import Path

root = Path(__file__).resolve().parent
nb = json.loads((root / 'network_arena.ipynb').read_text(encoding='utf-8'))
nb['cells'].append({
    'cell_type': 'code', 'execution_count': None, 'id': 'local-demo',
    'metadata': {}, 'outputs': [], 'source': [
        '# Локальный тест: сервер и два игрока. Только доверенные подключения.\n',
        'server = await start_server("127.0.0.1", port=5555)\n',
        'host_player = await start_client("127.0.0.1", port=5555)\n',
        'guest_player = await start_client("127.0.0.1", port=5555)\n',
    ],
})
path = root / 'play_local.ipynb'
if path.exists():
    raise SystemExit('play_local.ipynb уже существует; не перезаписываю')
path.write_text(json.dumps(nb, ensure_ascii=False, indent=1)+'\n', encoding='utf-8')
print(path.name)
