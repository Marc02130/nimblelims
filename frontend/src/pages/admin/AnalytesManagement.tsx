import React, { useState, useEffect, useMemo } from 'react';
import {
  Box,
  Typography,
  Button,
  Alert,
  CircularProgress,
  TextField,
  InputAdornment,
  IconButton,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogContentText,
  DialogActions,
} from '@mui/material';
import {
  Add,
  Edit,
  Delete,
  Search,
  Clear,
} from '@mui/icons-material';
import { DataGrid, GridColDef, GridActionsCellItem, GridRowParams } from '@mui/x-data-grid';
import { useUser } from '../../contexts/UserContext';
import { apiService } from '../../services/apiService';
import { FillHeightPage, FillHeightTable } from '../../components/common/FillHeightPage';
import AnalyteFormDialog from './AnalyteFormDialog';

interface Analyte {
  id: string;
  name: string;
  description?: string;
  active: boolean;
  created_at: string;
  modified_at: string;
}

const AnalytesManagement: React.FC = () => {
  const { hasPermission } = useUser();
  const [analytes, setAnalytes] = useState<Analyte[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [searchTerm, setSearchTerm] = useState('');
  const [formOpen, setFormOpen] = useState(false);
  const [selectedAnalyte, setSelectedAnalyte] = useState<Analyte | null>(null);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<Analyte | null>(null);

  const canEdit = hasPermission('config:edit') || hasPermission('test:configure');

  useEffect(() => {
    loadAnalytes();
  }, []);

  const loadAnalytes = async () => {
    try {
      setLoading(true);
      setError(null);
      const analytesData = await apiService.getAnalytes();
      // Handle both array return and paginated {analytes: [...]} wrapper
      const list = Array.isArray(analytesData) ? analytesData : (analytesData?.analytes || []);
      setAnalytes(list);
    } catch (err: unknown) {
      const error = err as { message?: string; response?: { status?: number; data?: { detail?: string; message?: string } } };
      if (error.response?.status === 403) {
        setError('You do not have permission to view analytes management');
      } else {
        setError(error.response?.data?.detail || 'Failed to load analytes');
      }
    } finally {
      setLoading(false);
    }
  };

  const filteredAnalytes = useMemo(() => {
    const list = Array.isArray(analytes) ? analytes : [];
    if (!searchTerm) return list;
    const term = searchTerm.toLowerCase();
    return list.filter(
      (analyte) =>
        analyte.name.toLowerCase().includes(term) ||
        analyte.description?.toLowerCase().includes(term)
    );
  }, [analytes, searchTerm]);

  const syncAliases = async (analyteId: string, desired: string[]) => {
    const existing: { id: string; alias: string }[] =
      (await apiService.getAnalyteAliases(analyteId)) || [];
    const existingMap = new Map(
      existing.map((e) => [e.alias.toLowerCase(), e]),
    );
    const desiredNorm = desired.map((a) => a.trim()).filter(Boolean);
    const desiredLower = new Set(desiredNorm.map((a) => a.toLowerCase()));

    for (const row of existing) {
      if (!desiredLower.has(row.alias.toLowerCase())) {
        await apiService.deleteAnalyteAlias(analyteId, row.id);
      }
    }
    for (const alias of desiredNorm) {
      if (!existingMap.has(alias.toLowerCase())) {
        await apiService.addAnalyteAlias(analyteId, alias);
      }
    }
  };

  const handleCreate = async (data: {
    name: string;
    description?: string;
    aliases?: string[];
  }) => {
    const created = await apiService.createAnalyte({
      name: data.name,
      description: data.description,
    });
    if (data.aliases?.length && created?.id) {
      await syncAliases(created.id, data.aliases);
    }
    await loadAnalytes();
  };

  const handleUpdate = async (data: {
    name: string;
    description?: string;
    aliases?: string[];
  }) => {
    if (!selectedAnalyte) return;
    await apiService.updateAnalyte(selectedAnalyte.id, {
      name: data.name,
      description: data.description,
    });
    if (data.aliases) {
      await syncAliases(selectedAnalyte.id, data.aliases);
    }
    await loadAnalytes();
    setSelectedAnalyte(null);
  };

  const handleDelete = async () => {
    if (!deleteTarget) return;
    try {
      await apiService.deleteAnalyte(deleteTarget.id);
      await loadAnalytes();
      setDeleteDialogOpen(false);
      setDeleteTarget(null);
    } catch (err: unknown) {
      const error = err as { message?: string; response?: { status?: number; data?: { detail?: string; message?: string } } };
      if (error.response?.status === 400) {
        setError(error.response?.data?.detail || 'Cannot delete analyte that is referenced in analyses');
      } else {
        setError(error.response?.data?.detail || 'Failed to delete analyte');
      }
      setDeleteDialogOpen(false);
    }
  };

  const columns: GridColDef[] = [
    {
      field: 'name',
      headerName: 'Analyte Name',
      width: 200,
      flex: 1,
    },
    {
      field: 'description',
      headerName: 'Description',
      width: 300,
      flex: 2,
    },
    {
      field: 'actions',
      type: 'actions',
      headerName: 'Actions',
      width: 120,
      getActions: (params: GridRowParams) => {
        const analyte = params.row as Analyte;
        const actions = [];

        if (canEdit) {
          actions.push(
            <GridActionsCellItem
              icon={<Edit />}
              label="Edit"
              onClick={() => {
                setSelectedAnalyte(analyte);
                setFormOpen(true);
              }}
            />,
            <GridActionsCellItem
              icon={<Delete />}
              label="Delete"
              onClick={() => {
                setDeleteTarget(analyte);
                setDeleteDialogOpen(true);
              }}
            />
          );
        }

        return actions;
      },
    },
  ];

  if (!canEdit && !hasPermission('sample:read')) {
    return (
      <Box>
        <Alert severity="warning">
          You do not have permission to view analytes management.
        </Alert>
      </Box>
    );
  }

  return (
    <FillHeightPage
      header={
        <>
          <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 2 }}>
            <Typography variant="h4">Analytes Management</Typography>
            {canEdit && (
              <Button
                variant="contained"
                startIcon={<Add />}
                onClick={() => {
                  setSelectedAnalyte(null);
                  setFormOpen(true);
                }}
              >
                Create Analyte
              </Button>
            )}
          </Box>

          {error && (
            <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError(null)}>
              {error}
            </Alert>
          )}

          <TextField
            fullWidth
            size="small"
            placeholder="Search analytes..."
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            InputProps={{
              startAdornment: (
                <InputAdornment position="start">
                  <Search />
                </InputAdornment>
              ),
              endAdornment: searchTerm && (
                <InputAdornment position="end">
                  <IconButton size="small" onClick={() => setSearchTerm('')} aria-label="Clear search">
                    <Clear />
                  </IconButton>
                </InputAdornment>
              ),
            }}
          />
        </>
      }
    >
      {loading ? (
        <Box display="flex" justifyContent="center" alignItems="center" flex={1}>
          <CircularProgress />
        </Box>
      ) : (
        <FillHeightTable>
          <DataGrid
            rows={filteredAnalytes}
            columns={columns}
            getRowId={(row) => row.id}
            pageSizeOptions={[10, 25, 50, 100]}
            initialState={{
              pagination: {
                paginationModel: { page: 0, pageSize: 25 },
              },
            }}
            disableRowSelectionOnClick
            slots={{
              noRowsOverlay: () => (
                <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '100%' }}>
                  <Typography>No analytes found</Typography>
                </Box>
              ),
            }}
          />
        </FillHeightTable>
      )}

      <AnalyteFormDialog
        open={formOpen}
        analyte={selectedAnalyte}
        existingNames={(analytes || []).map((a) => a.name)}
        onClose={() => {
          setFormOpen(false);
          setSelectedAnalyte(null);
        }}
        onSubmit={selectedAnalyte ? handleUpdate : handleCreate}
      />

      {/* Delete Confirmation Dialog */}
      <Dialog open={deleteDialogOpen} onClose={() => setDeleteDialogOpen(false)}>
        <DialogTitle>Confirm Delete</DialogTitle>
        <DialogContent>
          <DialogContentText>
            Are you sure you want to delete analyte <strong>{deleteTarget?.name}</strong>?
            <Box component="span" sx={{ display: 'block', mt: 1, color: 'warning.main' }}>
              This action cannot be undone. If this analyte is referenced in any analyses, the deletion will fail.
            </Box>
          </DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setDeleteDialogOpen(false)}>Cancel</Button>
          <Button onClick={handleDelete} color="error" variant="contained">
            Delete
          </Button>
        </DialogActions>
      </Dialog>
    </FillHeightPage>
  );
};

export default AnalytesManagement;

