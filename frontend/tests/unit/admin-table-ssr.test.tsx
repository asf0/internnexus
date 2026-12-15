// @vitest-environment node
import { describe, expect, it } from 'vitest';
import { renderToString } from 'react-dom/server';
import { AdminTable } from '@/components/admin/ui';

const rows = [{ id: 'r1', name: 'Only row' }];

describe('AdminTable before hydration', () => {
  it('renders every layout, each hidden outside its own width range', () => {
    const html = renderToString(
      <AdminTable
        dataSource={rows}
        rowKey="id"
        columns={[{ title: 'Name', dataIndex: 'name', key: 'name' }]}
      />
    );
    // Same thresholds as getTableViewport: phones < 768, tablets 768-1199, desktop >= 1200.
    // Tailwind's max-[N] is width < N, so each pair below splits the range exactly.
    expect(html).toContain('min-[768px]:hidden');
    expect(html).toContain('max-[768px]:hidden min-[1200px]:hidden');
    expect(html).toContain('max-[1200px]:hidden');
    expect(html.match(/Only row/g)).toHaveLength(3);
  });
});
