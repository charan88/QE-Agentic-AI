import { config } from './env';

export const Endpoints = {
  ui: {
    home: '/index.htm',
    register: '/register.htm',
    overview: '/overview.htm',
    activity: (accountId: string | number) => `/activity.htm?id=${accountId}`,
    openAccount: '/openaccount.htm',
    transfer: '/transfer.htm',
    billPay: '/billpay.htm',
    findTransactions: '/findtrans.htm',
    updateProfile: '/updateprofile.htm',
    requestLoan: '/requestloan.htm',
    logout: '/logout.htm'
  },
  api: {
    base: () => config.apiBaseUrl,
    login: (username: string, password: string) =>
      `${config.apiBaseUrl}/login/${encodeURIComponent(username)}/${encodeURIComponent(password)}`,
    customer: (id: string | number) => `${config.apiBaseUrl}/customers/${id}`,
    customerAccounts: (id: string | number) =>
      `${config.apiBaseUrl}/customers/${id}/accounts`,
    account: (id: string | number) => `${config.apiBaseUrl}/accounts/${id}`,
    accountTransactions: (id: string | number) =>
      `${config.apiBaseUrl}/accounts/${id}/transactions`,
    accountTransactionsByAmount: (id: string | number, amount: number) =>
      `${config.apiBaseUrl}/accounts/${id}/transactions/amount/${amount}`,
    accountTransactionsByDate: (id: string | number, date: string) =>
      `${config.apiBaseUrl}/accounts/${id}/transactions/date/${date}`,
    accountTransactionsByDateRange: (
      id: string | number,
      fromDate: string,
      toDate: string
    ) =>
      `${config.apiBaseUrl}/accounts/${id}/transactions/fromDate/${fromDate}/toDate/${toDate}`,
    transaction: (id: string | number) =>
      `${config.apiBaseUrl}/transactions/${id}`,
    createAccount: (
      customerId: string | number,
      newAccountType: number,
      fromAccountId: string | number
    ) =>
      `${config.apiBaseUrl}/createAccount?customerId=${customerId}&newAccountType=${newAccountType}&fromAccountId=${fromAccountId}`,
    transfer: (
      fromAccountId: string | number,
      toAccountId: string | number,
      amount: number
    ) =>
      `${config.apiBaseUrl}/transfer?fromAccountId=${fromAccountId}&toAccountId=${toAccountId}&amount=${amount}`,
    billPay: (accountId: string | number, amount: number) =>
      `${config.apiBaseUrl}/billpay?accountId=${accountId}&amount=${amount}`,
    requestLoan: (
      customerId: string | number,
      amount: number,
      downPayment: number,
      fromAccountId: string | number
    ) =>
      `${config.apiBaseUrl}/requestLoan?customerId=${customerId}&amount=${amount}&downPayment=${downPayment}&fromAccountId=${fromAccountId}`,
    deposit: (accountId: string | number, amount: number) =>
      `${config.apiBaseUrl}/deposit?accountId=${accountId}&amount=${amount}`,
    withdraw: (accountId: string | number, amount: number) =>
      `${config.apiBaseUrl}/withdraw?accountId=${accountId}&amount=${amount}`,
    updateCustomer: (id: string | number) =>
      `${config.apiBaseUrl}/customers/update/${id}`
  }
} as const;
