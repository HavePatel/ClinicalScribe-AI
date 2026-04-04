import { create } from 'zustand';

export interface Vitals {
  bp: string;
  hr: string;
  temp: string;
  spo2: string;
}

export interface Medication {
  id: string;
  name: string;
  dosage: string;
  status: 'active' | 'inactive';
}

export interface Visit {
  id: string;
  date: string;
  soap_json?: {
    vitals?: Vitals;
    subjective?: string;
    objective?: string;
    assessment?: string;
    plan?: string;
  };
}

export interface Patient {
  id: string;
  name: string;
  initials: string;
  age: number;
  gender: string;
  bloodType: string;
  phone: string;
  current_meds: Medication[];
  metadata: {
    allergies: string[];
    medical_history: string[];
    immunizations: string[];
  };
  visits: Visit[];
}

export interface BackendPatient {
  id: string;
  primary_doctor_id?: string | null;
  name?: string | null;
  date_of_birth?: string | null;
  age?: number | null;
  gender?: string | null;
  blood_type?: string | null;
  phone?: string | null;
  allergies?: string[] | null;
  history?: string | null;
  created_at?: string | null;
}

interface MedicalStore {
  patients: Patient[];
  currentPatient: Patient | null;
  currentVisit: Visit | null;
  setPatients: (patients: Patient[]) => void;
  setCurrentPatient: (patient: Patient | null) => void;
  setCurrentVisit: (visit: Visit | null) => void;
  addPatient: (patient: Patient) => void;
  updatePatient: (patient: Patient) => void;
}

export function calculateAge(dateOfBirth?: string | null): number {
  if (!dateOfBirth) {
    return 0;
  }

  const birthDate = new Date(dateOfBirth);
  if (Number.isNaN(birthDate.getTime())) {
    return 0;
  }

  const today = new Date();
  let age = today.getFullYear() - birthDate.getFullYear();
  const monthDelta = today.getMonth() - birthDate.getMonth();
  if (monthDelta < 0 || (monthDelta === 0 && today.getDate() < birthDate.getDate())) {
    age -= 1;
  }
  return Math.max(age, 0);
}

export function toPatientInitials(name?: string | null): string {
  return (name || 'Patient')
    .split(' ')
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() ?? '')
    .join('') || 'PT';
}

export function mapBackendPatient(patient: BackendPatient): Patient {
  return {
    id: patient.id,
    name: patient.name || 'Unnamed Patient',
    initials: toPatientInitials(patient.name),
    age: patient.age ?? calculateAge(patient.date_of_birth),
    gender: patient.gender || 'Not provided',
    bloodType: patient.blood_type || '--',
    phone: patient.phone || '--',
    current_meds: [],
    metadata: {
      allergies: patient.allergies || [],
      medical_history: patient.history ? [patient.history] : [],
      immunizations: [],
    },
    visits: [],
  };
}

export const useMedicalStore = create<MedicalStore>((set) => ({
  patients: [],
  currentPatient: null,
  currentVisit: null,
  setPatients: (patients) => set({ patients }),
  setCurrentPatient: (patient) => set({ currentPatient: patient }),
  setCurrentVisit: (visit) => set({ currentVisit: visit }),
  addPatient: (patient) => set((state) => ({ patients: [...state.patients, patient] })),
  updatePatient: (patient) =>
    set((state) => ({
      patients: state.patients.map((existingPatient) =>
        existingPatient.id === patient.id ? patient : existingPatient,
      ),
      currentPatient: state.currentPatient?.id === patient.id ? patient : state.currentPatient,
    })),
}));
