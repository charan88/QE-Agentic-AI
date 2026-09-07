export interface LoginCredentials {
  username: string;
  password: string;
}

export interface AccountSummary {
  id: string;
  balance: string;
  availableAmount: string;
}

export interface TransferResult {
  fromAccountId: string;
  toAccountId: string;
  amount: string;
  confirmation: string;
}

export interface TransactionRow {
  date: string;
  description: string;
  type: string;
  amount: string;
  balance: string;
}

export interface RegisterFormData {
  firstName: string;
  lastName: string;
  street: string;
  city: string;
  state: string;
  zipCode: string;
  phoneNumber: string;
  ssn: string;
  username: string;
  password: string;
  repeatedPassword?: string;
}
