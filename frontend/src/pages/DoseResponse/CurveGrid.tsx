import React, { useEffect, useState, useCallback } from 'react';
import { Box, Typography, Alert, CircularProgress, Pagination } from '@mui/material';
import { FixedSizeGrid, GridChildComponentProps } from 'react-window';
import { apiService } from '../../services/apiService';
import CurveThumbnail from './CurveThumbnail';
import { Category } from './CategorySidebar';

interface CurveResult {
  id: string;
  sample_id: string;
  compound_id?: string;
  curve_category: string;
  review_status: string;
  potency?: number;
  hill_slope?: number;
  r_squared?: number;
  thumbnail_svg?: string;
  quality_flag?: string;
}

interface Props {
  runId: string;
  category: Category;
  selectedId: string | null;
  onSelect: (id: string) => void;
  onReviewDone: () => void;
  containerWidth: number;
  containerHeight: number;
  refreshKey: number;
}

interface CellData {
  results: CurveResult[];
  selectedId: string | null;
  colCount: number;
  onSelect: (id: string) => void;
  onReview: (result: CurveResult, status: 'approved' | 'rejected' | 'flagged') => void;
}

const CELL_WIDTH = 216; // 200px card + padding
const CELL_HEIGHT = 196; // 180px card + padding
const PAGE_SIZE = 50;

const CurveCell = ({ columnIndex, rowIndex, style, data }: GridChildComponentProps<CellData>) => {
  const { results, selectedId, colCount, onSelect, onReview } = data;
  const idx = rowIndex * colCount + columnIndex;
  if (idx >= results.length) return <div style={style} />;
  const result = results[idx];
  return (
    <Box style={style} sx={{ p: 0.5 }}>
      <CurveThumbnail
        result={result}
        selected={result.id === selectedId}
        onSelect={() => onSelect(result.id)}
        onReview={(status) => onReview(result, status)}
      />
    </Box>
  );
};

const CurveGrid: React.FC<Props> = ({
  runId,
  category,
  selectedId,
  onSelect,
  onReviewDone,
  containerWidth,
  containerHeight,
  refreshKey,
}) => {
  const [results, setResults] = useState<CurveResult[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);

  const colCount = Math.max(1, Math.floor(containerWidth / CELL_WIDTH));

  const load = useCallback(async (pageNum: number) => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiService.getDoseResponseResults(runId, {
        category,
        page: pageNum,
        size: PAGE_SIZE,
      });
      setResults(res?.results ?? []);
      setTotalPages(res?.pages ?? 1);
    } catch (err: unknown) {
      const error = err as { message?: string; response?: { status?: number; data?: { detail?: string; message?: string } } };
      setError(error.response?.data?.detail || 'Failed to load curves');
    } finally {
      setLoading(false);
    }
  }, [runId, category]);

  useEffect(() => {
    setPage(1);
  }, [category, refreshKey]);

  useEffect(() => {
    load(page);
  }, [load, page, refreshKey]);

  const handleReview = useCallback(async (result: CurveResult, status: 'approved' | 'rejected' | 'flagged') => {
    try {
      await apiService.reviewDoseResponseResult(runId, result.id, status);
      // Optimistic update
      setResults((prev) =>
        prev.map((r) => (r.id === result.id ? { ...r, review_status: status } : r))
      );
      onReviewDone();
    } catch {
      // let grid reload on next refresh
    }
  }, [runId, onReviewDone]);

  const rowCount = Math.ceil(results.length / colCount);

  if (loading) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', flex: 1 }}>
        <CircularProgress />
      </Box>
    );
  }

  if (error) {
    return <Alert severity="error" sx={{ m: 2 }}>{error}</Alert>;
  }

  if (results.length === 0) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', flex: 1 }}>
        <Typography color="text.secondary">No curves in this category.</Typography>
      </Box>
    );
  }

  const gridHeight = Math.max(CELL_HEIGHT, containerHeight - (totalPages > 1 ? 52 : 0));
  const itemData: CellData = {
    results,
    selectedId,
    colCount,
    onSelect,
    onReview: handleReview,
  };

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', height: containerHeight }}>
      <FixedSizeGrid
        columnCount={colCount}
        columnWidth={CELL_WIDTH}
        rowCount={rowCount}
        rowHeight={CELL_HEIGHT}
        width={containerWidth}
        height={gridHeight}
        itemData={itemData}
      >
        {CurveCell}
      </FixedSizeGrid>
      {totalPages > 1 && (
        <Box sx={{ display: 'flex', justifyContent: 'center', pt: 1 }}>
          <Pagination
            count={totalPages}
            page={page}
            onChange={(_, v) => setPage(v)}
            size="small"
            siblingCount={1}
          />
        </Box>
      )}
    </Box>
  );
};

export default CurveGrid;
