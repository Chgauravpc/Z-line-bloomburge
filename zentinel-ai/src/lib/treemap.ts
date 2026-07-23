export type TreemapInput<T> = { value: number; item: T };
export type TreemapTile<T> = { x: number; y: number; w: number; h: number; item: T };

function worstRatio(row: number[], length: number): number {
  const sum = row.reduce((a, b) => a + b, 0);
  const max = Math.max(...row);
  const min = Math.min(...row);
  const s2 = sum * sum;
  const l2 = length * length;
  return Math.max((l2 * max) / s2, s2 / (l2 * min));
}

function layoutRow<T>(
  row: TreemapInput<T>[],
  rowValue: number,
  rect: { x: number; y: number; w: number; h: number },
  horizontal: boolean,
): TreemapTile<T>[] {
  const length = horizontal ? rect.h : rect.w;
  const rowThickness = rowValue / length;
  let offset = 0;
  const tiles: TreemapTile<T>[] = [];
  for (const r of row) {
    const size = r.value / rowThickness;
    if (horizontal) {
      tiles.push({ x: rect.x, y: rect.y + offset, w: rowThickness, h: size, item: r.item });
    } else {
      tiles.push({ x: rect.x + offset, y: rect.y, w: size, h: rowThickness, item: r.item });
    }
    offset += size;
  }
  return tiles;
}

export function squarify<T>(
  inputs: TreemapInput<T>[],
  rect: { x: number; y: number; w: number; h: number },
): TreemapTile<T>[] {
  const total = inputs.reduce((a, b) => a + b.value, 0);
  if (total <= 0 || inputs.length === 0) return [];

  const scale = (rect.w * rect.h) / total;
  const scaled = inputs.map((i) => ({ value: Math.max(i.value * scale, 0.0001), item: i.item }));

  const tiles: TreemapTile<T>[] = [];
  let remaining = [...scaled];
  let currentRect = { ...rect };

  while (remaining.length > 0) {
    const horizontal = currentRect.w >= currentRect.h;
    const length = horizontal ? currentRect.h : currentRect.w;

    let row: TreemapInput<T>[] = [remaining[0]];
    let rowValue = remaining[0].value;
    let i = 1;
    for (; i < remaining.length; i++) {
      const next = remaining[i];
      const testRow = [...row, next];
      const testValue = rowValue + next.value;
      if (
        worstRatio(
          testRow.map((r) => r.value),
          length,
        ) <=
        worstRatio(
          row.map((r) => r.value),
          length,
        )
      ) {
        row = testRow;
        rowValue = testValue;
      } else {
        break;
      }
    }

    tiles.push(...layoutRow(row, rowValue, currentRect, horizontal));
    remaining = remaining.slice(row.length);

    const rowThickness = rowValue / length;
    if (horizontal) {
      currentRect = {
        x: currentRect.x + rowThickness,
        y: currentRect.y,
        w: currentRect.w - rowThickness,
        h: currentRect.h,
      };
    } else {
      currentRect = {
        x: currentRect.x,
        y: currentRect.y + rowThickness,
        w: currentRect.w,
        h: currentRect.h - rowThickness,
      };
    }
  }

  return tiles;
}
