import React, { useState, useEffect } from 'react';
import {
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  Button,
  TextField,
  Box,
  Alert,
  Grid,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
} from '@mui/material';
import { Formik, Form, Field, FieldProps } from 'formik';
import * as Yup from 'yup';
import { apiService } from '../../services/apiService';
import { isBaseUnit } from './unitBase';

interface UnitFormDialogProps {
  open: boolean;
  unit?: {
    id: string;
    name: string;
    description?: string;
    multiplier?: number | string | null;
    type: string;
    type_name?: string;
    active: boolean;
    is_base?: boolean;
  } | null;
  existingNames: string[];
  units?: Array<{
    id: string;
    name: string;
    type: string;
    type_name?: string;
    multiplier?: number | string | null;
    is_base?: boolean;
    active: boolean;
  }>;
  onClose: () => void;
  onSubmit: (data: {
    name: string;
    description?: string;
    multiplier?: number | string | null;
    type: string;
    active?: boolean;
  }) => Promise<void>;
}

const validationSchema = Yup.object({
  name: Yup.string()
    .required('Unit name is required')
    .min(1, 'Name must be at least 1 character')
    .max(255, 'Name must be less than 255 characters'),
  description: Yup.string().max(500, 'Description must be less than 500 characters'),
  multiplier: Yup.number()
    .transform((value, originalValue) => (originalValue === '' || originalValue === null ? undefined : value))
    .typeError('Multiplier is required')
    .required('Multiplier is required')
    .moreThan(0, 'Multiplier must be greater than zero'),
  type: Yup.string().required('Unit type is required'),
});

const UnitFormDialog: React.FC<UnitFormDialogProps> = ({
  open,
  unit,
  existingNames,
  units = [],
  onClose,
  onSubmit,
}) => {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [unitTypes, setUnitTypes] = useState<Array<{ id: string; name: string }>>([]);

  const isEdit = !!unit;

  useEffect(() => {
    if (open) {
      loadUnitTypes();
    }
  }, [open]);

  const loadUnitTypes = async () => {
    try {
      const types = await apiService.getListEntries('unit_types');
      setUnitTypes(types || []);
    } catch (err: unknown) {
      console.error('Failed to load unit types:', err);
    }
  };

  const initialValues = {
    name: unit?.name || '',
    description: unit?.description || '',
    multiplier: unit?.multiplier ?? null,
    type: unit?.type || '',
    active: unit?.active ?? true,
  };

  const handleSubmit = async (values: {
    name: string;
    description?: string;
    multiplier?: number | string | null;
    type: string;
    active?: boolean;
  }) => {
    setLoading(true);
    setError(null);

    try {
      // Check for uniqueness (excluding current unit if editing)
      if (existingNames.includes(values.name) && (!isEdit || values.name !== unit.name)) {
        setError('A unit with this name already exists');
        setLoading(false);
        return;
      }

      await onSubmit({
        name: values.name,
        description: values.description || undefined,
        multiplier: values.multiplier !== null && values.multiplier !== undefined ? values.multiplier : undefined,
        type: values.type,
        active: values.active,
      });
      onClose();
    } catch (err: unknown) {
      const error = err as { message?: string; response?: { status?: number; data?: { detail?: string; message?: string } } };
      setError(error.response?.data?.detail || 'Failed to save unit');
    } finally {
      setLoading(false);
    }
  };

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth>
      <Formik
        initialValues={initialValues}
        validationSchema={validationSchema}
        onSubmit={handleSubmit}
        enableReinitialize
      >
        {({ errors, touched, isValid, values, setFieldValue }) => {
          const otherBases = units.filter(
            (row) =>
              row.active &&
              row.type === values.type &&
              row.id !== unit?.id &&
              isBaseUnit(row)
          );
          const thisIsBase = !!unit && isBaseUnit(unit);
          const lockAtOne = !!values.type && otherBases.length === 0 && (!isEdit || thisIsBase || units.filter((row) => row.type === values.type && row.id !== unit?.id).length === 0);
          const baseName = otherBases[0]?.name;
          const multiplierHelp = lockAtOne
            ? 'This is the base unit for the type. Its multiplier is 1.'
            : baseName
              ? `How many ${baseName} are in one of this unit. The base multiplier is 1.`
              : 'How many of the base unit are in one of this unit. The base multiplier is 1.';
          return (
          <Form>
            <DialogTitle>{isEdit ? 'Edit Unit' : 'Create New Unit'}</DialogTitle>
            <DialogContent>
              {error && (
                <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError(null)}>
                  {error}
                </Alert>
              )}

              <Box sx={{ pt: 2 }}>
                <Grid container spacing={2}>
                  <Grid size={{ xs: 12, sm: 6 }}>
                    <Field name="name">
                      {({ field, meta }: FieldProps) => (
                        <TextField
                          {...field}
                          label="Unit Name"
                          fullWidth
                          required
                          margin="normal"
                          helperText={meta.touched && meta.error ? meta.error : 'Unique identifier for this unit (e.g., g/L, mg, mL)'}
                          error={meta.touched && !!meta.error}
                        />
                      )}
                    </Field>
                  </Grid>

                  <Grid size={{ xs: 12, sm: 6 }}>
                    <FormControl fullWidth required margin="normal">
                      <InputLabel>Unit Type</InputLabel>
                      <Select
                        value={values.type}
                        onChange={(e) => {
                          const typeId = e.target.value;
                          setFieldValue('type', typeId);
                          const bases = units.filter(
                            (row) => row.active && row.type === typeId && row.id !== unit?.id && isBaseUnit(row)
                          );
                          const others = units.filter((row) => row.type === typeId && row.id !== unit?.id);
                          if (bases.length === 0 && (others.length === 0 || (unit && isBaseUnit(unit)))) {
                            setFieldValue('multiplier', 1);
                          }
                        }}
                        error={touched.type && !!errors.type}
                        label="Unit Type"
                      >
                        {unitTypes.map((type) => (
                          <MenuItem key={type.id} value={type.id}>
                            {type.name}
                          </MenuItem>
                        ))}
                      </Select>
                    </FormControl>
                  </Grid>

                  <Grid size={{ xs: 12, sm: 6 }}>
                    <Field name="multiplier">
                      {({ field, meta, form }: FieldProps) => (
                        <TextField
                          {...field}
                          label="Multiplier"
                          type="number"
                          fullWidth
                          required
                          margin="normal"
                          disabled={lockAtOne}
                          inputProps={{ min: 0, step: 0.000000001 }}
                          helperText={meta.touched && meta.error ? meta.error : multiplierHelp}
                          error={meta.touched && !!meta.error}
                          value={lockAtOne ? 1 : (field.value ?? '')}
                          onChange={(e) => {
                            const value = e.target.value === '' ? null : parseFloat(e.target.value);
                            // field.onChange needs an event with target.name; without it Formik
                            // ignored the change, so edits to this field were silently dropped.
                            form.setFieldValue(field.name, value);
                          }}
                        />
                      )}
                    </Field>
                  </Grid>

                  <Grid size={12}>
                    <Field name="description">
                      {({ field, meta }: FieldProps) => (
                        <TextField
                          {...field}
                          label="Description"
                          fullWidth
                          multiline
                          rows={3}
                          margin="normal"
                          helperText={meta.touched && meta.error ? meta.error : 'Optional description for this unit'}
                          error={meta.touched && !!meta.error}
                        />
                      )}
                    </Field>
                  </Grid>
                </Grid>
              </Box>
            </DialogContent>
            <DialogActions>
              <Button onClick={onClose} disabled={loading}>
                Cancel
              </Button>
              <Button type="submit" variant="contained" disabled={loading || !isValid}>
                {loading ? 'Saving...' : isEdit ? 'Update' : 'Create'}
              </Button>
            </DialogActions>
          </Form>
          );
        }}
      </Formik>
    </Dialog>
  );
};

export default UnitFormDialog;

