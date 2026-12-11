import React, { useState, useEffect } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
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
  Chip,
} from '@mui/material';
import {
  Add,
  Edit,
  Delete,
  Search,
  Clear,
  ArrowBack,
  Calculate,
} from '@mui/icons-material';
import { DataGrid, GridColDef, GridActionsCellItem, GridRowParams } from '@mui/x-data-grid';
import { useUser } from '../../contexts/UserContext';
import { apiService, ApiService } from '../../services/apiService';
import { FillHeightPage, FillHeightTable } from '../../components/common/FillHeightPage';
import AnalyteRuleForm from './AnalyteRuleForm';
import CalculationActivationDialog from '../../components/analyses/CalculationActivationDialog';

interface AnalyteRule {
  analyte_id: string;
  analyte_name: string;
  data_type?: string;
  high_value?: number;
  low_value?: number;
  significant_figures?: number;
  is_required: boolean;
  reported_name?: string;
  calculation?: string;
  default_value?: string;
  calculation_config_name?: string | null;
  calculation_config_version?: number | null;
  calculation_config_state?: string | null;
}

interface Analysis {
  id: string;
  name: string;
}

const AnalysisAnalytesConfig: React.FC = () => {
  const { analysisId } = useParams<{ analysisId: string }>();
  const navigate = useNavigate();
  const { user, hasPermission } = useUser();
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const [rules, setRules] = useState<AnalyteRule[]>([]);
  const [dataTypes, setDataTypes] = useState<Array<{ id: string; name: string }>>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [searchTerm, setSearchTerm] = useState('');
  const [formOpen, setFormOpen] = useState(false);
  const [selectedRule, setSelectedRule] = useState<AnalyteRule | null>(null);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<AnalyteRule | null>(null);
  const [reviewTarget, setReviewTarget] = useState<AnalyteRule | null>(null);

  const canEdit = hasPermission('config:edit') || hasPermission('test:configure');
  const canActivateCalculation = user?.role === 'Administrator';

  useEffect(() => {
    if (analysisId) {
      loadData();
    }
  }, [analysisId]);

  const loadData = async () => {
    if (!analysisId) return;
    
    try {
      setLoading(true);
      setError(null);
      
      const [analysesResponse, rulesData, dataTypesData] = await Promise.all([
        apiService.getAnalyses({ page: 1, size: 500 }),
        apiService.getAnalysisAnalyteRules(analysisId).catch(() => []),
        apiService.getListEntries('data_types').catch(() => {
          // Fallback to common data types if list doesn't exist
          return [
            { id: '1', name: 'numeric' },
            { id: '2', name: 'text' },
            { id: '3', name: 'boolean' },
          ];
        }),
      ]);

      const analysesData = ApiService.unwrapAnalysesList(analysesResponse);
      const foundAnalysis = analysesData.find((a: Analysis) => a.id === analysisId);
      if (!foundAnalysis) {
        setError('Analysis not found');
        return;
      }

      setAnalysis(foundAnalysis);
      setRules(rulesData || []);
      setDataTypes(dataTypesData || []);
    } catch (err: unknown) {
      const error = err as { message?: string; response?: { status?: number; data?: { detail?: string; message?: string } } };
      if (error.response?.status === 403) {
        setError('You do not have permission to view analysis-analytes configuration');
      } else {
        setError(error.response?.data?.detail || 'Failed to load configuration');
      }
    } finally {
      setLoading(false);
    }
  };

  const filteredRules = React.useMemo(() => {
    if (!searchTerm) return rules;
    const term = searchTerm.toLowerCase();
    return rules.filter(
      (rule) =>
        rule.analyte_name.toLowerCase().includes(term) ||
        rule.data_type?.toLowerCase().includes(term) ||
        rule.reported_name?.toLowerCase().includes(term)
    );
  }, [rules, searchTerm]);

  const handleCreate = async (data: {
    analyte_id: string;
    data_type?: string;
    list_id?: string;
    high_value?: number;
    low_value?: number;
    significant_figures?: number | null;
    calculation?: string | null;
    reported_name?: string | null;
    is_required: boolean;
    default_value?: string | null;
  }) => {
    if (!analysisId) return;
    await apiService.createAnalysisAnalyteRule(analysisId, data);
    await loadData();
  };

  const handleUpdate = async (data: {
    analyte_id: string;
    data_type?: string;
    list_id?: string;
    high_value?: number;
    low_value?: number;
    significant_figures?: number | null;
    calculation?: string | null;
    reported_name?: string | null;
    is_required: boolean;
    default_value?: string | null;
  }) => {
    if (!analysisId || !selectedRule) return;
    await apiService.updateAnalysisAnalyteRule(analysisId, selectedRule.analyte_id, data);
    await loadData();
    setSelectedRule(null);
  };

  const handleDelete = async () => {
    if (!analysisId || !deleteTarget) return;
    try {
      await apiService.deleteAnalysisAnalyteRule(analysisId, deleteTarget.analyte_id);
      await loadData();
      setDeleteDialogOpen(false);
      setDeleteTarget(null);
    } catch (err: unknown) {
      const error = err as { message?: string; response?: { status?: number; data?: { detail?: string; message?: string } } };
      setError(error.response?.data?.detail || 'Failed to delete analyte rule');
      setDeleteDialogOpen(false);
    }
  };

  const formatRange = (low?: number, high?: number) => {
    if (low === undefined && high === undefined) return 'N/A';
    if (low === undefined) return `≤ ${high}`;
    if (high === undefined) return `≥ ${low}`;
    return `${low} - ${high}`;
  };

  const columns: GridColDef[] = [
    {
      field: 'analyte_name',
      headerName: 'Analyte',
      width: 200,
      flex: 1,
    },
    {
      field: 'data_type',
      headerName: 'Data Type',
      width: 120,
      valueGetter: (value) => value || 'N/A',
    },
    {
      field: 'range',
      headerName: 'Range',
      width: 150,
      valueGetter: (value, row) => formatRange((row as AnalyteRule).low_value, (row as AnalyteRule).high_value),
    },
    {
      field: 'significant_figures',
      headerName: 'Sig Figs',
      width: 100,
      valueGetter: (value) => value ?? 'N/A',
    },
    {
      field: 'is_required',
      headerName: 'Required',
      width: 100,
      renderCell: (params) => (
        <Chip
          label={params.value ? 'Yes' : 'No'}
          size="small"
          color={params.value ? 'primary' : 'default'}
        />
      ),
    },
    {
      field: 'reported_name',
      headerName: 'Reported Name',
      width: 150,
      valueGetter: (value) => value || 'N/A',
    },
    {
      field: 'calculation_config_state',
      headerName: 'Calculation',
      width: 170,
      renderCell: (params) => {
        const rule = params.row as AnalyteRule;
        if (!rule.calculation_config_state) return 'None';
        return (
          <Chip
            size="small"
            color={rule.calculation_config_state === 'active' ? 'success' : 'warning'}
            label={`${rule.calculation_config_state}, version ${rule.calculation_config_version}`}
          />
        );
      },
    },
    {
      field: 'actions',
      type: 'actions',
      headerName: 'Actions',
      width: 160,
      getActions: (params: GridRowParams) => {
        const rule = params.row as AnalyteRule;
        const actions = [];

        if (canActivateCalculation && rule.calculation_config_state === 'draft') {
          actions.push(
            <GridActionsCellItem
              icon={<Calculate />}
              label="Review calculation"
              onClick={() => setReviewTarget(rule)}
            />
          );
        }

        if (canEdit) {
          actions.push(
            <GridActionsCellItem
              icon={<Edit />}
              label="Edit"
              onClick={() => {
                setSelectedRule(rule);
                setFormOpen(true);
              }}
            />,
            <GridActionsCellItem
              icon={<Delete />}
              label="Delete"
              onClick={() => {
                setDeleteTarget(rule);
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
          You do not have permission to view analysis-analytes configuration.
        </Alert>
      </Box>
    );
  }

  if (!loading && !analysis) {
    return (
      <Box>
        {/* Show the load error (permission, server) rather than masking it as "not found". */}
        <Alert severity="error">{error || 'Analysis not found'}</Alert>
      </Box>
    );
  }

  return (
    <FillHeightPage
      header={
        <>
          <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 2 }}>
            <Box>
              <Button
                startIcon={<ArrowBack />}
                onClick={() => navigate('/admin/analyses')}
                sx={{ mb: 1 }}
              >
                Back to Analyses
              </Button>
              <Typography variant="h4">
                Configure Analytes: {analysis?.name || '…'}
              </Typography>
            </Box>
            {canEdit && (
              <Button
                variant="contained"
                startIcon={<Add />}
                onClick={() => {
                  setSelectedRule(null);
                  setFormOpen(true);
                }}
              >
                Add Analyte Rule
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
            placeholder="Search analytes, data types, or reported names..."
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
            rows={filteredRules}
            columns={columns}
            getRowId={(row) => row.analyte_id}
            pageSizeOptions={[10, 25, 50]}
            initialState={{
              pagination: {
                paginationModel: { page: 0, pageSize: 25 },
              },
            }}
            disableRowSelectionOnClick
            slots={{
              noRowsOverlay: () => (
                <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '100%' }}>
                  <Typography>No analyte rules configured</Typography>
                </Box>
              ),
            }}
          />
        </FillHeightTable>
      )}

      <AnalyteRuleForm
        open={formOpen}
        analysisId={analysisId || ''}
        rule={selectedRule}
        existingAnalyteIds={rules.map((r) => r.analyte_id)}
        dataTypes={dataTypes}
        onClose={() => {
          setFormOpen(false);
          setSelectedRule(null);
        }}
        onSubmit={selectedRule ? handleUpdate : handleCreate}
      />

      {reviewTarget && (
        <CalculationActivationDialog
          open
          analysisId={analysisId || ''}
          analyteId={reviewTarget.analyte_id}
          analyteName={reviewTarget.analyte_name}
          onClose={() => setReviewTarget(null)}
          onActivated={loadData}
        />
      )}

      <Dialog open={deleteDialogOpen} onClose={() => setDeleteDialogOpen(false)}>
        <DialogTitle>Confirm Delete</DialogTitle>
        <DialogContent>
          <DialogContentText>
            Are you sure you want to remove the analyte rule for <strong>{deleteTarget?.analyte_name}</strong>?
            <Box component="span" sx={{ display: 'block', mt: 1, color: 'warning.main' }}>
              This will remove all validation rules for this analyte in this analysis.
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

export default AnalysisAnalytesConfig;

