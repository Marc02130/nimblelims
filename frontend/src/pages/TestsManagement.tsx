import React, { useState, useEffect } from 'react';
import {
  Box,
  Typography,
  Dialog,
  DialogTitle,
  DialogContent,
  Alert,
  CircularProgress,
  Tooltip,
} from '@mui/material';
import { DataGrid, GridColDef, GridActionsCellItem } from '@mui/x-data-grid';
import EditIcon from '@mui/icons-material/Edit';
import TestForm from '../components/tests/TestForm';
import { apiService, addClientFilterIfNeeded } from '../services/apiService';
import { apiErrorText } from '../utils/apiErrorText';
import { formatCalendarDay, formatInstant } from '../utils/localDate';
import { useUser } from '../contexts/UserContext';
import { FillHeightPage, FillHeightTable } from '../components/common/FillHeightPage';

interface Test {
  id: string;
  name: string;
  description?: string;
  status: string;
  sample_id: string;
  analysis_id: string;
  technician_id?: string;
  test_date?: string;
  review_date?: string;
  created_at: string;
  modified_at?: string;
  status_name?: string;
  sample_name?: string;
  analysis_name?: string;
  technician_name?: string;
}

const TestsManagement: React.FC = () => {
  const { hasPermission, user } = useUser();
  const [tests, setTests] = useState<Test[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedTest, setSelectedTest] = useState<Test | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [lookupData, setLookupData] = useState<{
    statuses: { id: string; name: string }[];
    users: { id: string; name: string; username?: string }[];
  }>({
    statuses: [],
    users: [],
  });

  const canUpdate = hasPermission('test:update');
  const canManageUsers = hasPermission('user:manage');

  useEffect(() => {
    loadData();
  }, []);

  const loadData = async () => {
    try {
      setLoading(true);
      
      // Build filters - RLS will automatically filter, but we can add client_id for non-System clients
      const filters: Record<string, string | undefined> = {};
      const filteredFilters = addClientFilterIfNeeded(
        filters,
        user?.client_id,
        user?.role
      );
      
      const [testsData, statusesRaw] = await Promise.all([
        apiService.getTests(filteredFilters),
        apiService.getListEntries('test_status'),
      ]);
      const statuses = Array.isArray(statusesRaw) ? statusesRaw : [];

      // Only try to get users if user has permission
      let users: { id: string; name: string; username?: string }[] = [];
      if (canManageUsers) {
        try {
          const usersData = await apiService.getUsers();
          users = Array.isArray(usersData) ? usersData : (usersData?.users ?? []);
        } catch (err) {
          // Silently fail if users endpoint is not available
          console.warn('Users endpoint not available or access denied');
        }
      }

      // Enrich tests with names for display – ensure we map over an array
      const testsList = Array.isArray(testsData?.tests) ? testsData.tests : [];
      const enrichedTests = testsList.map((test: Test & {
        sample?: { name?: string };
        analysis?: { name?: string };
        technician?: { name?: string; username?: string };
      }) => ({
        ...test,
        status_name: statuses.find((s: { id: string; name: string }) => s.id === test.status)?.name || 'Unknown',
        sample_name: test.sample?.name || 'Unknown',
        analysis_name: test.analysis?.name || 'Unknown',
        technician_name: test.technician ? (test.technician.name || test.technician.username) : 'Unassigned',
      }));

      setTests(enrichedTests);
      setLookupData({ statuses, users });
    } catch (err: unknown) {
      const error = err as { message?: string; response?: { status?: number; data?: { detail?: unknown; message?: string } } };
      if (error.response?.status === 403) {
        setError('Access denied: You do not have permission to view these tests. Client users can only view tests for samples from their own client\'s projects.');
      } else if (error.response?.status === 404) {
        setError('No tests found. This may be due to access restrictions.');
      } else {
        setError(apiErrorText(err, 'Failed to load tests'));
      }
    } finally {
      setLoading(false);
    }
  };

  const handleEdit = async (testId: string) => {
    try {
      const test = await apiService.getTest(testId);
      setSelectedTest(test);
      setShowForm(true);
    } catch (err: unknown) {
      setError(apiErrorText(err, 'Failed to load test'));
    }
  };

  const handleUpdateTest = async (testData: unknown) => {
    if (!selectedTest) return;
    // The open form renders the refusal. Setting the page alert as well showed
    // the same sentence twice.
    await apiService.updateTest(selectedTest.id, testData);
    await loadData();
    setShowForm(false);
    setSelectedTest(null);
  };

  const columns: GridColDef[] = [
    { field: 'name', headerName: 'Test Name', width: 200, flex: 1 },
    { 
      field: 'status_name', 
      headerName: 'Status', 
      width: 150,
    },
    { 
      field: 'sample_name', 
      headerName: 'Sample', 
      width: 150,
    },
    { 
      field: 'analysis_name', 
      headerName: 'Analysis', 
      width: 200,
    },
    { 
      field: 'technician_name', 
      headerName: 'Technician', 
      width: 150,
    },
    { 
      field: 'test_date', 
      headerName: 'Test Date', 
      width: 120,
      valueGetter: (value) => formatCalendarDay(value),
    },
    { 
      field: 'review_date', 
      headerName: 'Review Date', 
      width: 120,
      valueGetter: (value) => formatCalendarDay(value),
    },
    { 
      field: 'modified_at', 
      headerName: 'Last Modified', 
      width: 200,
      valueGetter: (value) => (value ? formatInstant(value) : ''),
    },
    {
      field: 'actions',
      type: 'actions',
      headerName: 'Actions',
      width: 100,
      getActions: (params) => [
        <GridActionsCellItem
          key={`edit-${params.id}`}
          icon={
            <Tooltip title="Edit test">
              <EditIcon />
            </Tooltip>
          }
          label="Edit"
          onClick={() => handleEdit(params.id as string)}
          disabled={!canUpdate}
          aria-label={`Edit test ${params.row.name}`}
        />,
      ],
    },
  ];

  return (
    <FillHeightPage
      header={
        <>
          <Box display="flex" justifyContent="space-between" alignItems="center" mb={2}>
            <Typography variant="h4">Tests Management</Typography>
          </Box>

          {error && (
            <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError(null)}>
              {error}
            </Alert>
          )}

          {!canUpdate && (
            <Alert severity="info" sx={{ mb: 2 }}>
              You have read-only access. Contact your administrator for update permissions.
            </Alert>
          )}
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
            rows={tests}
            columns={columns}
            pageSizeOptions={[10, 25, 50, 100]}
            initialState={{
              pagination: {
                paginationModel: { page: 0, pageSize: 25 },
              },
            }}
            disableRowSelectionOnClick
          />
        </FillHeightTable>
      )}

      {/* Test Form Dialog */}
      <Dialog
        open={showForm}
        onClose={() => {
          setShowForm(false);
          setSelectedTest(null);
        }}
        maxWidth="md"
        fullWidth
        aria-labelledby="test-form-dialog-title"
      >
        <DialogTitle id="test-form-dialog-title">
          Edit Test: {selectedTest?.name}
        </DialogTitle>
        <DialogContent>
          <TestForm
            test={selectedTest || undefined}
            lookupData={lookupData}
            onSubmit={handleUpdateTest}
            onCancel={() => {
              setShowForm(false);
              setSelectedTest(null);
            }}
          />
        </DialogContent>
      </Dialog>
    </FillHeightPage>
  );
};

export default TestsManagement;

