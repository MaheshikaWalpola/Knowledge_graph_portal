import React, { useEffect, useState } from "react";
import {
  Box,
  Typography,
  Card,
  CardContent,
  FormControl,
  Select,
  MenuItem,
  Chip,
} from "@mui/material";
import { API } from "../../../config";

// The model list comes from the backend (GET /validation/models): backend/models.yaml merged with the
// models the Kiste server offers right now and the cloud providers whose API keys are set; the dropdown
// shows the catalog entries, greyed out when the backend cannot call them at the moment (the Kiste server
// does not host the model right now, or the provider's API key is not set). The list is read again each
// time the dropdown opens, so a model Kiste brings back appears without a page reload.
// Nothing is hard-coded here, so the dropdown always matches what the backend can actually call.

export default function ModelSelector({
  selectedModel,
  onModelChange,
  description = "Choose the AI model for intelligent header-to-schema matching",
  // Also offer the cloud providers (Claude, OpenAI); false keeps the list to the Kiste models
  includeCloud = false,
}) {
  const [models, setModels] = useState([]);
  const [loadError, setLoadError] = useState(false);

  useEffect(() => {
    let cancelled = false;
    loadModels(() => cancelled);
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [includeCloud]);

  function loadModels(isCancelled = () => false) {
    fetch(`${API}/validation/models`)
      .then((res) => (res.ok ? res.json() : Promise.reject(new Error(`HTTP ${res.status}`))))
      .then((data) => {
        if (isCancelled()) return;
        // The catalog models (backend/models.yaml). Models the Kiste server hosts but the catalog does not
        // list (small test builds, embedding models) stay out until they are added to models.yaml.
        const offered = (data.models || []).filter(
          (m) => m.in_catalog !== false && (includeCloud || m.provider === "kiste")
        );
        setModels(offered);
        setLoadError(false);
      })
      .catch(() => { if (!isCancelled()) setLoadError(true); });
  }

  // Why a model cannot be used right now (empty when it can)
  const unavailableNote = (model) => {
    if (!model || model.available !== false) return "";
    return model.provider === "kiste" ? "not on the Kiste server right now" : "API key not set";
  };

  const labelOf = (model) => model.label;

  const renderModel = (model) => (
    <MenuItem key={model.model} value={model.model} disabled={model.available === false}>
      <Box sx={{ display: "flex", flexDirection: "column", width: "100%" }}>
        <Box sx={{ display: "flex", alignItems: "center", gap: 1 }}>
          <Typography variant="body2" sx={{ fontWeight: 600 }}>
            {labelOf(model)}
          </Typography>
          {model.tag && (
            <Chip
              label={model.tag}
              size="small"
              variant="outlined"
              sx={{ height: 18, fontSize: "0.65rem", ml: "auto" }}
            />
          )}
        </Box>
        <Box sx={{ display: "flex", alignItems: "center", gap: 1, mt: 0.25, ml: 3 }}>
          <Typography variant="caption" color="textSecondary">
            {unavailableNote(model) ? `${unavailableNote(model)}. ${model.description}` : model.description}
          </Typography>
          {model.context_window && (
            <Typography
              variant="caption"
              sx={{
                ml: "auto",
                color: "var(--text-secondary, #94a3b8)",
                fontFamily: "monospace",
                fontSize: "0.65rem",
              }}
            >
              ctx: {model.context_window}
            </Typography>
          )}
        </Box>
      </Box>
    </MenuItem>
  );

  return (
    <Card variant="outlined" sx={{ position: "relative", overflow: "visible" }}>
      <CardContent>
        <Typography variant="subtitle1" sx={{ mb: 0.5 }}>
          AI Model
        </Typography>
        <Typography variant="body2" color="textSecondary" gutterBottom>
          {description}
        </Typography>

        <FormControl fullWidth size="small" sx={{ mt: 1.5 }}>
          <Select
            value={selectedModel}
            onChange={(e) => onModelChange(e.target.value)}
            onOpen={() => loadModels()}
            displayEmpty
            renderValue={(value) => {
              const model = models.find((m) => m.model === value);
              // The list is still loading or could not be read: show the stored value as it is
              if (!model) return value || "Select a model";
              return (
                <Box sx={{ display: "flex", alignItems: "center", gap: 1 }}>
                  <span>{labelOf(model)}</span>
                  {model.tag && (
                    <Chip
                      label={model.tag}
                      size="small"
                      variant="outlined"
                      sx={{ height: 20, fontSize: "0.7rem", ml: "auto" }}
                    />
                  )}
                </Box>
              );
            }}
            sx={{
              "& .MuiSelect-select": {
                display: "flex",
                alignItems: "center",
              },
            }}
          >
            {models.map(renderModel)}
            {models.length === 0 && selectedModel && (
              <MenuItem value={selectedModel}>{selectedModel}</MenuItem>
            )}
          </Select>
        </FormControl>
        {unavailableNote(models.find((m) => m.model === selectedModel)) && (
          <Typography variant="caption" color="warning.main" sx={{ display: "block", mt: 0.5 }}>
            This model is {unavailableNote(models.find((m) => m.model === selectedModel))}. Generation with it will
            fail until it is back; pick another model or ask the Kiste admins.
          </Typography>
        )}
        {loadError && (
          <Typography variant="caption" color="error" sx={{ display: "block", mt: 0.5 }}>
            The model list could not be loaded from the server. The current selection is kept.
          </Typography>
        )}
      </CardContent>
    </Card>
  );
}
