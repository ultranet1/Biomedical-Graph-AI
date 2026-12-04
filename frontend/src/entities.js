// one colour per entity type, used everywhere
export const ENTITY = {
  Patient: { color: "#0E7C7B", tint: "#E3F2F1", noun: "Patient" },
  Disease: { color: "#8E3B6B", tint: "#F5E7EF", noun: "Disease" },
  Drug: { color: "#2E5BBA", tint: "#E6EDF9", noun: "Drug" },
  Treatment: { color: "#A66A00", tint: "#F8EEDC", noun: "Treatment" },
  Symptom: { color: "#5E7D3A", tint: "#ECF2E3", noun: "Symptom or side effect" },
};
export const ALERT = "#C2362B";
export const colorOf = (label) => (ENTITY[label] || { color: "#5B6B7F" }).color;

// tool names as shown in the query trace
export const TOOL_LABEL = {
  get_patient_profile: "Read patient record",
  check_medication_safety: "Check medication safety",
  find_treatment_options: "Find treatment options",
  explain_patient_symptoms: "Trace symptoms to causes",
  get_disease_info: "Look up disease",
  get_drug_info: "Look up drug",
  check_drug_interaction: "Check drug interaction",
  lookup_symptom: "Look up symptom",
  find_patients: "Find matching patients",
  search_knowledge_graph: "Search the graph",
};
