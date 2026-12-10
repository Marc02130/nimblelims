import React, { useState, useEffect, useMemo } from 'react';
import {
  Box,
  Grid,
  TextField,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  Button,
  Typography,
  Divider,
  Tooltip,
  IconButton,
  Alert,
  CircularProgress,
  List,
  ListItem,
} from '@mui/material';
import ScienceIcon from '@mui/icons-material/Science';
import HelpOutlineIcon from '@mui/icons-material/HelpOutline';
import { DatePicker } from '@mui/x-date-pickers/DatePicker';
import { LocalizationProvider } from '@mui/x-date-pickers/LocalizationProvider';
import { AdapterDateFns } from '@mui/x-date-pickers/AdapterDateFns';
import { Formik, Form, Field, FieldProps } from 'formik';
import * as Yup from 'yup';
import { useNavigate } from 'react-router-dom';
import CustomAttributeField from '../common/CustomAttributeField';
import { apiService } from '../../services/apiService';
import { useUser } from '../../contexts/UserContext';
import { apiErrorText } from '../../utils/apiErrorText';
import { calendarDateInput, localDateString, parseCalendarDate } from '../../utils/localDate';

/** Shows experiments this sample participated in (view-only, used in SampleForm when readOnly). */
function SampleExperimentsSection({ sampleId }: { sampleId: string }) {
  const navigate = useNavigate();
  const [experiments, setExperiments] = useState<{ execution_id: string; experiment_id: string; experiment_name: string; replicate_number: number }[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    apiService
      .getSampleExperiments(sampleId)
      .then((res: { experiments?: { execution_id: string; experiment_id: string; experiment_name: string; replicate_number: number }[] }) => {
        if (!cancelled) setExperiments(res?.experiments ?? []);
      })
      .catch(() => {
        if (!cancelled) setExperiments([]);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => { cancelled = true; };
  }, [sampleId]);

  if (loading) return <Box sx={{ mt: 2 }}><CircularProgress size={24} /></Box>;
  if (experiments.length === 0) return null;

  return (
    <Box sx={{ mt: 3 }}>
      <Divider sx={{ my: 2 }} />
      <Typography variant="subtitle1" fontWeight={600} gutterBottom>
        Participated in these Experiments / Processes
      </Typography>
      <List dense disablePadding>
        {experiments.map((ex) => (
          <ListItem key={ex.execution_id} disablePadding>
            <Button
              size="small"
              startIcon={<ScienceIcon />}
              onClick={() => navigate(`/experiments/${ex.experiment_id}`)}
              sx={{ textTransform: 'none', justifyContent: 'flex-start' }}
            >
              {ex.experiment_name}
              {ex.replicate_number > 1 ? ` (replicate ${ex.replicate_number})` : ''}
            </Button>
          </ListItem>
        ))}
      </List>
    </Box>
  );
}

interface CustomAttributeRules {
  max_length?: number;
  min_length?: number;
  min?: number;
  max?: number;
  min_date?: string;
  max_date?: string;
  options?: string[];
}

interface CustomAttributeConfig {
  id: string;
  entity_type: string;
  attr_name: string;
  data_type: 'text' | 'number' | 'date' | 'boolean' | 'select';
  validation_rules: CustomAttributeRules;
  description?: string;
  active: boolean;
}

interface LookupOption {
  id: string;
  name: string;
}

interface SampleRecord {
  id?: string;
  name?: string;
  description?: string;
  due_date?: string | null;
  received_date?: string | null;
  report_date?: string | null;
  sample_type?: string;
  status?: string;
  matrix?: string;
  temperature?: number | null;
  qc_type?: string | null;
  custom_attributes?: Record<string, unknown>;
}

interface SampleFormValues {
  name: string;
  description: string;
  due_date: string | null;
  received_date: string | null;
  report_date: string | null;
  sample_type: string;
  status: string;
  matrix: string;
  temperature: number | null;
  qc_type: string | null;
  custom_attributes: Record<string, unknown>;
}

interface SampleFormProps {
  sample?: SampleRecord;
  lookupData: {
    sampleTypes: LookupOption[];
    statuses: LookupOption[];
    matrices: LookupOption[];
    qcTypes: LookupOption[];
    projects: LookupOption[];
  };
  onSubmit: (data: Partial<SampleFormValues>) => Promise<void>;
  onCancel: () => void;
  /** When true, form is read-only (view mode). Overrides permission for display. */
  readOnly?: boolean;
}

const buildCustomAttributesValidation = (configs: CustomAttributeConfig[]) => {
  const customAttrsSchema: Record<string, Yup.AnySchema> = {};
  
  configs.forEach((config) => {
    if (!config.active) return;
    
    // Use the attribute name directly (not the full path)
    const fieldName = config.attr_name;
    let fieldSchema: Yup.AnySchema | null = null;
    
    switch (config.data_type) {
      case 'text': {
        let textSchema = Yup.string().nullable();
        if (config.validation_rules?.max_length) {
          textSchema = textSchema.max(config.validation_rules.max_length);
        }
        if (config.validation_rules?.min_length) {
          textSchema = textSchema.min(config.validation_rules.min_length);
        }
        fieldSchema = textSchema;
        break;
      }
      
      case 'number': {
        let numberSchema = Yup.number()
          .nullable()
          .transform((value, originalValue) => {
            // Handle empty strings
            if (originalValue === '' || originalValue === null || originalValue === undefined) {
              return null;
            }
            // Parse number
            const parsed = typeof originalValue === 'string' ? parseFloat(originalValue) : originalValue;
            // Return null for NaN instead of NaN
            return isNaN(parsed) ? null : parsed;
          })
          .test('is-number', 'Must be a valid number', (value) => {
            if (value === null || value === undefined) return true; // Allow null/undefined
            return typeof value === 'number' && !isNaN(value);
          });
        if (config.validation_rules?.min !== undefined) {
          numberSchema = numberSchema.min(
            config.validation_rules.min,
            `Value must be at least ${config.validation_rules.min}`
          );
        }
        if (config.validation_rules?.max !== undefined) {
          numberSchema = numberSchema.max(
            config.validation_rules.max,
            `Value must be at most ${config.validation_rules.max}`
          );
        }
        fieldSchema = numberSchema;
        break;
      }
      
      case 'date': {
        // Date values come as ISO strings, so we need to transform them
        let dateSchema = Yup.mixed()
          .nullable()
          .transform((value, _originalValue) => {
            // If it's already a Date, return it
            if (value instanceof Date) return value;
            // If it's a string (ISO format), convert to Date
            if (typeof value === 'string' && value) {
              const date = new Date(value);
              return isNaN(date.getTime()) ? null : date;
            }
            return null;
          })
          .test('is-date', 'Must be a valid date', (value) => {
            if (value === null || value === undefined) return true; // Allow null/undefined
            return value instanceof Date && !isNaN(value.getTime());
          });
        if (config.validation_rules?.min_date) {
          const minDateValue = config.validation_rules.min_date;
          dateSchema = dateSchema.test(
            'min-date',
            `Date must be on or after ${minDateValue}`,
            function(value) {
              if (!value) return true; // Allow null/undefined
              const minDate = new Date(minDateValue);
              return (value as Date) >= minDate;
            }
          );
        }
        if (config.validation_rules?.max_date) {
          const maxDateValue = config.validation_rules.max_date;
          dateSchema = dateSchema.test(
            'max-date',
            `Date must be on or before ${maxDateValue}`,
            function(value) {
              if (!value) return true; // Allow null/undefined
              const maxDate = new Date(maxDateValue);
              return (value as Date) <= maxDate;
            }
          );
        }
        fieldSchema = dateSchema;
        break;
      }
      
      case 'boolean':
        fieldSchema = Yup.boolean().nullable();
        break;
      
      case 'select': {
        const options = config.validation_rules?.options || [];
        fieldSchema = Yup.string().oneOf([...options, ''], `Must be one of: ${options.join(', ')}`).nullable();
        break;
      }
      
      default:
        fieldSchema = Yup.mixed().nullable();
    }
    
    if (fieldSchema) {
      customAttrsSchema[fieldName] = fieldSchema;
    }
  });
  
  // Return as a nested object structure for custom_attributes
  // Use noUnknown(true) to allow fields not in the schema (e.g., inactive fields)
  return {
    custom_attributes: Yup.object().shape(customAttrsSchema).noUnknown(true).nullable()
  };
};

const SampleForm: React.FC<SampleFormProps> = ({
  sample,
  lookupData,
  onSubmit,
  onCancel,
  readOnly: readOnlyProp = false,
}) => {
  const { hasPermission } = useUser();
  const [loading, setLoading] = useState(false);
  const [customAttributeConfigs, setCustomAttributeConfigs] = useState<CustomAttributeConfig[]>([]);
  const [configsError, setConfigsError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [loadingConfigs, setLoadingConfigs] = useState(false);
  const isEditMode = !!sample;
  const canUpdate = hasPermission('sample:update');
  /** View mode: explicitly read-only, or no update permission */
  const isViewMode = readOnlyProp || !canUpdate;

  useEffect(() => {
    loadCustomAttributeConfigs();
  }, []);

  const loadCustomAttributeConfigs = async () => {
    try {
      setLoadingConfigs(true);
      setConfigsError(null);
      const response = await apiService.getCustomAttributeConfigs({
        entity_type: 'samples',
        active: true,
      });
      setCustomAttributeConfigs(response.configs || []);
    } catch (err: unknown) {
      const error = err as { message?: string; response?: { status?: number; data?: { detail?: unknown; message?: string } } };
      setConfigsError((error.response?.data?.detail as string | undefined) || 'Failed to load custom fields');
      console.error('Error loading custom attribute configs:', err);
    } finally {
      setLoadingConfigs(false);
    }
  };

  const validationSchema = useMemo(() => Yup.object({
    name: Yup.string().min(1, 'Sample name is required').max(255, 'Name must be less than 255 characters'),
    description: Yup.string().nullable(),
    due_date: Yup.date().nullable(), // Due dates can be in the future (scheduled) or past (late samples)
    received_date: Yup.date().nullable().max(new Date(), 'Received date cannot be in the future'),
    report_date: Yup.date().nullable().max(new Date(), 'Report date cannot be in the future'),
    sample_type: Yup.string().nullable(),
    status: Yup.string().nullable(),
    matrix: Yup.string().nullable(),
    temperature: Yup.number().nullable().min(-273.15, 'Temperature must be at least -273.15°C').max(1000, 'Temperature must be at most 1000°C'),
    qc_type: Yup.string().nullable(),
    ...buildCustomAttributesValidation(customAttributeConfigs),
  }), [customAttributeConfigs]);

  const initialValues: SampleFormValues = {
    name: sample?.name || '',
    description: sample?.description || '',
    due_date: sample?.due_date || null,
    received_date: sample?.received_date || null,
    report_date: sample?.report_date || null,
    sample_type: sample?.sample_type || '',
    status: sample?.status || '',
    matrix: sample?.matrix || '',
    temperature: sample?.temperature ?? null,
    qc_type: sample?.qc_type || '',
    custom_attributes: sample?.custom_attributes || {},
  };

  const handleSubmit = async (values: SampleFormValues) => {
    setLoading(true);
    setSubmitError(null);
    try {
      // Prepare update data (only include fields that are set)
      const updateData: Partial<SampleFormValues> = {};
      if (values.name !== undefined) updateData.name = values.name;
      if (values.description !== undefined) updateData.description = values.description;
      if (values.due_date !== null && values.due_date !== undefined) updateData.due_date = values.due_date;
      if (values.received_date !== null && values.received_date !== undefined) updateData.received_date = values.received_date;
      if (values.report_date !== null && values.report_date !== undefined) updateData.report_date = values.report_date;
      if (values.sample_type) updateData.sample_type = values.sample_type;
      if (values.status) updateData.status = values.status;
      if (values.matrix) updateData.matrix = values.matrix;
      if (values.temperature !== null && values.temperature !== undefined) updateData.temperature = values.temperature;
      if (values.qc_type) updateData.qc_type = values.qc_type;
      if (Object.keys(values.custom_attributes || {}).length > 0) {
        updateData.custom_attributes = values.custom_attributes;
      }

      await onSubmit(updateData);
    } catch (error) {
      setSubmitError(apiErrorText(error, 'Could not save the sample'));
    } finally {
      setLoading(false);
    }
  };

  if (loadingConfigs) {
    return (
      <Box display="flex" justifyContent="center" alignItems="center" minHeight="200px">
        <CircularProgress />
      </Box>
    );
  }

  return (
    <Box sx={{ p: 2 }}>
      {isViewMode && sample && (
        <Alert severity="info" sx={{ mb: 2 }}>
          View-only. You do not have permission to update this sample, or opened in view mode.
        </Alert>
      )}

      {configsError && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {configsError}
        </Alert>
      )}

      {submitError && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setSubmitError(null)}>
          {submitError}
        </Alert>
      )}

      <Formik
        initialValues={initialValues}
        validationSchema={validationSchema}
        onSubmit={handleSubmit}
        enableReinitialize
        validateOnChange={true}
        validateOnBlur={true}
      >
        {({ values, errors, touched, setFieldValue, setFieldTouched, validateField }) => (
          <Form>
            <Grid container spacing={3}>
              <Grid size={12}>
                <Typography variant="h6" gutterBottom>
                  Sample Information
                </Typography>
                <Divider sx={{ mb: 2 }} />
              </Grid>

              <Grid size={{ xs: 12, sm: 6 }}>
                <Field name="name">
                  {({ field, meta }: FieldProps) => (
                    <TextField
                      {...field}
                      label="Sample Name"
                      fullWidth
                      required
                      error={meta.touched && !!meta.error}
                      helperText={meta.touched && meta.error}
                      disabled={isViewMode}
                    />
                  )}
                </Field>
              </Grid>

              <Grid size={{ xs: 12, sm: 6 }}>
                <Field name="description">
                  {({ field, meta }: FieldProps) => (
                    <TextField
                      {...field}
                      label="Description"
                      fullWidth
                      multiline
                      rows={2}
                      error={meta.touched && !!meta.error}
                      helperText={meta.touched && meta.error}
                      disabled={isViewMode}
                    />
                  )}
                </Field>
              </Grid>

              <Grid size={{ xs: 12, sm: 4 }}>
                <LocalizationProvider dateAdapter={AdapterDateFns}>
                  <DatePicker
                    label="Due Date"
                    value={parseCalendarDate(values.due_date)}
                    onChange={(date) => {
                      if (date) {
                        // Format date in local timezone as YYYY-MM-DD
                        const year = date.getFullYear();
                        const month = String(date.getMonth() + 1).padStart(2, '0');
                        const day = String(date.getDate()).padStart(2, '0');
                        setFieldValue('due_date', `${year}-${month}-${day}`);
                      } else {
                        setFieldValue('due_date', null);
                      }
                    }}
                    slotProps={{
                      textField: {
                        fullWidth: true,
                        error: touched.due_date && !!errors.due_date,
                        helperText: touched.due_date && errors.due_date ? String(errors.due_date) : undefined,
                        disabled: isViewMode,
                      },
                    }}
                  />
                </LocalizationProvider>
              </Grid>

              <Grid size={{ xs: 12, sm: 4 }}>
                <TextField
                  label="Received Date"
                  type="date"
                  fullWidth
                  disabled={isViewMode}
                  value={calendarDateInput(values.received_date)}
                  onChange={(event) => setFieldValue('received_date', event.target.value || null)}
                  InputLabelProps={{ shrink: true }}
                  inputProps={{ max: localDateString() }}
                  error={touched.received_date && !!errors.received_date}
                  helperText={touched.received_date && errors.received_date ? String(errors.received_date) : undefined}
                />
              </Grid>

              <Grid size={{ xs: 12, sm: 4 }}>
                <TextField
                  label="Report Date"
                  type="date"
                  fullWidth
                  disabled={isViewMode}
                  value={calendarDateInput(values.report_date)}
                  onChange={(event) => setFieldValue('report_date', event.target.value || null)}
                  InputLabelProps={{ shrink: true }}
                  inputProps={{ max: localDateString() }}
                  error={touched.report_date && !!errors.report_date}
                  helperText={touched.report_date && errors.report_date ? String(errors.report_date) : undefined}
                />
              </Grid>

              <Grid size={{ xs: 12, sm: 6 }}>
                <FormControl fullWidth>
                  <InputLabel>Sample Type</InputLabel>
                  <Select
                    value={values.sample_type || ''}
                    onChange={(e) => setFieldValue('sample_type', e.target.value)}
                    error={touched.sample_type && !!errors.sample_type}
                    disabled={isViewMode}
                  >
                    <MenuItem value="">None</MenuItem>
                    {lookupData.sampleTypes.map((type) => (
                      <MenuItem key={type.id} value={type.id}>
                        {type.name}
                      </MenuItem>
                    ))}
                  </Select>
                </FormControl>
              </Grid>

              <Grid size={{ xs: 12, sm: 6 }}>
                <FormControl fullWidth>
                  <InputLabel>Status</InputLabel>
                  <Select
                    value={values.status || ''}
                    onChange={(e) => setFieldValue('status', e.target.value)}
                    error={touched.status && !!errors.status}
                    disabled={isViewMode}
                  >
                    <MenuItem value="">None</MenuItem>
                    {lookupData.statuses.map((status) => (
                      <MenuItem key={status.id} value={status.id}>
                        {status.name}
                      </MenuItem>
                    ))}
                  </Select>
                </FormControl>
                <Tooltip title="Edit status: Requires sample:update permission" arrow>
                  <IconButton size="small" sx={{ ml: 1, mt: -1 }}>
                    <HelpOutlineIcon fontSize="small" />
                  </IconButton>
                </Tooltip>
              </Grid>

              <Grid size={{ xs: 12, sm: 6 }}>
                <FormControl fullWidth>
                  <InputLabel>Matrix</InputLabel>
                  <Select
                    value={values.matrix || ''}
                    onChange={(e) => setFieldValue('matrix', e.target.value)}
                    error={touched.matrix && !!errors.matrix}
                    disabled={isViewMode}
                  >
                    <MenuItem value="">None</MenuItem>
                    {lookupData.matrices.map((matrix) => (
                      <MenuItem key={matrix.id} value={matrix.id}>
                        {matrix.name}
                      </MenuItem>
                    ))}
                  </Select>
                </FormControl>
              </Grid>

              <Grid size={{ xs: 12, sm: 6 }}>
                <Field name="temperature">
                  {({ field, meta }: FieldProps) => (
                    <TextField
                      {...field}
                      label="Temperature (°C)"
                      type="number"
                      fullWidth
                      error={meta.touched && !!meta.error}
                      helperText={meta.touched && meta.error}
                      disabled={isViewMode}
                    />
                  )}
                </Field>
              </Grid>

              <Grid size={{ xs: 12, sm: 6 }}>
                <FormControl fullWidth>
                  <InputLabel>QC Type</InputLabel>
                  <Select
                    value={values.qc_type || ''}
                    onChange={(e) => setFieldValue('qc_type', e.target.value || null)}
                    error={touched.qc_type && !!errors.qc_type}
                    disabled={isViewMode}
                  >
                    <MenuItem value="">None</MenuItem>
                    {lookupData.qcTypes.map((qcType) => (
                      <MenuItem key={qcType.id} value={qcType.id}>
                        {qcType.name}
                      </MenuItem>
                    ))}
                  </Select>
                </FormControl>
              </Grid>

              {/* Custom Attributes */}
              {customAttributeConfigs.length > 0 && (
                <>
                  <Grid size={12}>
                    <Divider sx={{ my: 2 }} />
                    <Typography variant="h6" gutterBottom>
                      Custom Attributes
                    </Typography>
                  </Grid>
                  {customAttributeConfigs.map((config) => {
                    const fieldError = errors?.custom_attributes && typeof errors.custom_attributes === 'object' && !Array.isArray(errors.custom_attributes)
                      ? (errors.custom_attributes as Record<string, unknown>)[config.attr_name]
                      : undefined;
                    const fieldTouched = touched?.custom_attributes && typeof touched.custom_attributes === 'object' && !Array.isArray(touched.custom_attributes)
                      ? (touched.custom_attributes as Record<string, unknown>)[config.attr_name]
                      : false;

                    return (
                      <Grid size={{ xs: 12, sm: 6 }} key={config.id}>
                        <CustomAttributeField
                          config={config}
                          value={values.custom_attributes?.[config.attr_name]}
                          onChange={(value) => {
                            const newCustomAttrs = { ...values.custom_attributes };
                            if (value === null || value === undefined || value === '') {
                              delete newCustomAttrs[config.attr_name];
                            } else {
                              newCustomAttrs[config.attr_name] = value;
                            }
                            const fieldPath = `custom_attributes.${config.attr_name}`;
                            setFieldValue('custom_attributes', newCustomAttrs);
                            // Mark field as touched and trigger validation
                            setFieldTouched(fieldPath, true);
                            // Trigger validation immediately
                            setTimeout(() => {
                              validateField(fieldPath);
                            }, 0);
                          }}
                          onBlur={() => {
                            const fieldPath = `custom_attributes.${config.attr_name}`;
                            setFieldTouched(fieldPath, true);
                            validateField(fieldPath);
                          }}
                          error={Boolean(fieldTouched) && Boolean(fieldError)}
                          helperText={fieldTouched && fieldError ? String(fieldError) : config.description}
                        />
                      </Grid>
                    );
                  })}
                </>
              )}
            </Grid>

            {isViewMode && sample?.id && <SampleExperimentsSection sampleId={sample.id} />}

            <Box sx={{ display: 'flex', justifyContent: 'flex-end', gap: 2, mt: 3 }}>
              <Button onClick={onCancel} disabled={loading}>
                {isViewMode && sample ? 'Close' : 'Cancel'}
              </Button>
              {!isViewMode && (
                <Button
                  type="submit"
                  variant="contained"
                  disabled={loading}
                  aria-label={isEditMode ? 'Update sample' : 'Create sample'}
                >
                  {loading ? 'Saving...' : isEditMode ? 'Update' : 'Create'}
                </Button>
              )}
            </Box>
          </Form>
        )}
      </Formik>
    </Box>
  );
};

export default SampleForm;

