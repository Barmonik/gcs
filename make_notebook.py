"""Собрать notebook из arena.py: python3 make_notebook.py."""
import json
from pathlib import Path

root = Path(__file__).resolve().parent
source = (root / 'arena.py').read_text(encoding='utf-8')
starts = [i for i, line in enumerate(source.splitlines(keepends=True)) if line.startswith('# %% ')]
lines = source.splitlines(keepends=True)
assert len(starts) == 6
starts.append(len(lines))
cells = []
for index in range(6):
    cells.append({
        'cell_type': 'code', 'execution_count': None, 'id': f'arena-cell-{index+1}',
        'metadata': {}, 'outputs': [],
        'source': lines[starts[index]:starts[index+1]],
    })
notebook = {
    'cells': cells,
    'metadata': {
        'kernelspec': {'display_name': 'Python 3 (ipykernel)',
                       'language': 'python', 'name': 'python3'},
        'language_info': {'name': 'python', 'version': '3.10'},
    },
    'nbformat': 4, 'nbformat_minor': 5,
}
(root / 'network_arena.ipynb').write_text(
    json.dumps(notebook, ensure_ascii=False, indent=1)+'\n', encoding='utf-8')
print('Создан network_arena.ipynb: 6 ячеек')
