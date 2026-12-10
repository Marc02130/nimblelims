import React, { useEffect, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  FormControl,
  InputLabel,
  MenuItem,
  Select,
  Typography,
} from '@mui/material';
import { apiService, ApiService } from '../../../services/apiService';
import { useUser } from '../../../contexts/UserContext';
import { FillHeightPage } from '../../../components/common/FillHeightPage';
import SchemaChrome from './SchemaChrome';

const SCREENS = [
  { key: 'receive', label: 'Receive' },
  { key: 'samples.list', label: 'Samples list' },
  { key: 'samples.detail', label: 'Samples detail' },
];

/**
 * Scrollport for one side of the layout editor.
 * FillHeightPage is height-locked with overflow hidden so DataGrid pages can
 * own scrolling. These columns are plain lists, so each one must shrink
 * (minHeight 0) and scroll itself. Without that, fields past the viewport
 * are clipped and the outer page scroller never sees the overflow.
 */
const columnSx = {
  flex: '1 1 0',
  minWidth: 0,
  minHeight: 0,
  display: 'flex',
  flexDirection: 'column',
  overflow: 'hidden',
} as const;

const listSx = {
  flex: '1 1 0',
  minHeight: 0,
  overflowY: 'auto',
} as const;

const SchemaLayouts: React.FC = () => {
  const { hasPermission } = useUser();
  const canEdit = hasPermission('layout:edit') || hasPermission('schema:edit');
  const [roles, setRoles] = useState<Array<{ id: string; name: string }>>([]);
  const [roleId, setRoleId] = useState('');
  const [screen, setScreen] = useState('samples.list');
  const [tables, setTables] = useState<Array<{ id: string; physical_name?: string }>>([]);
  const [available, setAvailable] = useState<Array<{
    id: string;
    display_name?: string;
    physical_name?: string;
    status?: string;
  }>>([]);
  const [onLayout, setOnLayout] = useState<Array<{
    column_id: string;
    display_name?: string;
    physical_name?: string;
    section?: string;
    sort_order?: number;
  }>>([]);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  useEffect(() => {
    apiService
      .getRoles()
      .then((d) => {
        const list = Array.isArray(d) ? d : [];
        setRoles(list);
        if (list[0]) setRoleId(list[0].id);
      })
      .catch((e) => setError(ApiService.formatError(e, 'Failed to load roles')));
    apiService
      .getSchemaTables()
      .then((d) => setTables(Array.isArray(d) ? d : []))
      .catch(() => setTables([]));
  }, []);

  const load = async () => {
    if (!roleId || !tables.length) return;
    try {
      const samples = tables.find((t) => t.physical_name === 'samples') || tables[0];
      const [cols, layout] = await Promise.all([
        apiService.getSchemaColumns(samples.id),
        apiService.getSchemaLayout(roleId, screen),
      ]);
      const columnList = (Array.isArray(cols) ? cols : []) as Array<{
        id: string;
        display_name?: string;
        physical_name?: string;
        status?: string;
      }>;
      const all = columnList.filter((c) => c.status === 'active');
      const fields = ((layout as { fields?: Array<{
        column_id: string;
        display_name?: string;
        physical_name?: string;
        section?: string;
        sort_order?: number;
      }> } | null)?.fields) || [];
      const onIds = new Set(fields.map((f) => f.column_id));
      setOnLayout(fields);
      setAvailable(all.filter((c) => !onIds.has(c.id)));
      setError(null);
    } catch (err) {
      setError(ApiService.formatError(err, 'Failed to load layout'));
    }
  };

  useEffect(() => {
    void load();
  }, [roleId, screen, tables]);

  const add = (col: { id: string; display_name?: string }) => {
    setOnLayout((prev) => [
      ...prev,
      { column_id: col.id, display_name: col.display_name, sort_order: prev.length },
    ]);
    setAvailable((prev) => prev.filter((c) => c.id !== col.id));
  };

  const remove = (field: { column_id: string; display_name?: string; physical_name?: string }) => {
    setOnLayout((prev) => prev.filter((f) => f.column_id !== field.column_id));
    setAvailable((prev) => [
      ...prev,
      { id: field.column_id, display_name: field.display_name || field.column_id },
    ]);
  };

  const save = async () => {
    try {
      await apiService.putSchemaLayout({
        role_id: roleId,
        screen_key: screen,
        fields: onLayout.map((f, i) => ({
          column_id: f.column_id,
          sort_order: i,
          section: f.section,
        })),
      });
      setInfo('Layout saved. This does not change the database.');
      await load();
    } catch (err) {
      setError(ApiService.formatError(err, 'Could not save layout'));
    }
  };

  return (
    <FillHeightPage
      header={
        <SchemaChrome>
          {error && (
            <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError(null)}>
              {error}
            </Alert>
          )}
          {info && (
            <Alert severity="info" sx={{ mb: 2 }} onClose={() => setInfo(null)}>
              {info}
            </Alert>
          )}
          <Box display="flex" gap={2} mb={2}>
            <FormControl size="small" sx={{ minWidth: 200 }}>
              <InputLabel>Role</InputLabel>
              <Select label="Role" value={roleId} onChange={(e) => setRoleId(e.target.value)}>
                {roles.map((r) => (
                  <MenuItem key={r.id} value={r.id}>
                    {r.name}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>
            <FormControl size="small" sx={{ minWidth: 200 }}>
              <InputLabel>Screen</InputLabel>
              <Select label="Screen" value={screen} onChange={(e) => setScreen(e.target.value)}>
                {SCREENS.map((s) => (
                  <MenuItem key={s.key} value={s.key}>
                    {s.label}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>
            {canEdit && (
              <Button variant="contained" onClick={() => void save()}>
                Save layout
              </Button>
            )}
          </Box>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
            Membership only. Fields not added here are not shown. Read-only comes from
            privileges, not a hide toggle. Asked-for and routing are not layout screens.
          </Typography>
        </SchemaChrome>
      }
    >
      <Box
        display="flex"
        gap={3}
        px={1}
        sx={{ flex: '1 1 0', minHeight: 0, minWidth: 0, overflow: 'hidden' }}
      >
        <Box sx={columnSx}>
          <Typography variant="subtitle2" sx={{ flexShrink: 0 }}>
            Available (this role can read)
          </Typography>
          <Box
            data-testid="schema-layout-available"
            aria-label="Available fields"
            sx={listSx}
          >
            {available.map((c) => (
              <Button key={c.id} fullWidth sx={{ justifyContent: 'flex-start' }} onClick={() => add(c)}>
                {c.display_name}
              </Button>
            ))}
          </Box>
        </Box>
        <Box sx={columnSx}>
          <Typography variant="subtitle2" sx={{ flexShrink: 0 }}>
            On this layout
          </Typography>
          <Box
            data-testid="schema-layout-editor"
            aria-label="Layout editor"
            sx={listSx}
          >
            {onLayout.length === 0 && (
              <Typography variant="body2" color="text.secondary">
                No layout — default is all readable fields.
              </Typography>
            )}
            {onLayout.map((f) => (
              <Button
                key={f.column_id}
                fullWidth
                sx={{ justifyContent: 'flex-start' }}
                onClick={() => remove(f)}
              >
                {f.display_name || f.physical_name || f.column_id}
              </Button>
            ))}
          </Box>
        </Box>
      </Box>
    </FillHeightPage>
  );
};

export default SchemaLayouts;
