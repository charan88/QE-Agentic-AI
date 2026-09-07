export interface Address {
  street: string;
  city: string;
  state: string;
  zipCode: string;
}

export interface Customer {
  id: string;
  firstName: string;
  lastName: string;
  address: Address;
  phoneNumber: string;
  ssn: string;
  username: string;
  password?: string;
}

export interface Account {
  id: string;
  customerId: string;
  type: 'CHECKING' | 'SAVINGS' | string;
  balance: number;
  availableBalance?: number;
}

export interface Transaction {
  id: string;
  accountId: string;
  date: string;
  type: string;
  amount: number;
  description?: string;
  availableBalance?: number;
  balance?: number;
}

export interface Payee {
  name: string;
  address: {
    street: string;
    city: string;
    state: string;
    zipCode: string;
  };
  phoneNumber: string;
  accountNumber: string;
}

export interface BillPayResult {
  fromAccountId: string;
  toAccountId: string;
  amount: string;
  payeeName: string;
  status: string;
  result: string;
}

export interface LoanResponse {
  approved: boolean;
  accountId?: string;
  responseDescription?: string;
  loanResponse?: string;
  response?: string;
  accountIdFromResponse?: string;
}
