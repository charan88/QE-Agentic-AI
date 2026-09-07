function randInt(min: number, max: number): number {
  return Math.floor(Math.random() * (max - min + 1)) + min;
}

export function uniqueNumber(min: number, max: number): number {
  return randInt(min, max);
}

export function generateUniqueUsername(prefix = 'pbuser'): string {
  const stamp = Date.now().toString(36);
  const r = Math.random().toString(36).slice(2, 8);
  return `${prefix}_${stamp}_${r}`.toLowerCase();
}

const FIRST_NAMES = [
  'John', 'Jane', 'Alex', 'Maria', 'Liam', 'Olivia', 'Noah', 'Emma',
  'Lucas', 'Sophia', 'Mason', 'Ava', 'Ethan', 'Mia', 'Logan', 'Zara'
];
const LAST_NAMES = [
  'Smith', 'Johnson', 'Brown', 'Garcia', 'Miller', 'Davis', 'Wilson',
  'Anderson', 'Thomas', 'Moore', 'Martin', 'Lee', 'Walker', 'Hall', 'Young', 'King'
];
const CITIES = [
  'Springfield', 'Riverdale', 'Fairview', 'Madison', 'Franklin',
  'Greenville', 'Bristol', 'Clinton', 'Georgetown', 'Salem'
];
const STATES = ['CA', 'NY', 'TX', 'FL', 'IL', 'WA', 'CO', 'MA', 'OH', 'PA'];
const STREETS = [
  'Main St', 'Oak Ave', 'Pine Rd', 'Maple Dr', 'Cedar Ln',
  'Elm St', 'Park Blvd', 'Lake Rd', 'Hill St', 'Sunset Dr'
];
const PAYEE_FIRST = [
  'Acme', 'Globex', 'Initech', 'Umbrella', 'Stark', 'Wayne', 'Wonka',
  'Hooli', 'Pied Piper', 'Soylent', 'Massive Dynamic', 'Cyberdyne'
];
const PAYEE_LAST = [
  'Corp', 'Industries', 'Holdings', 'LLC', 'Group', 'Systems', 'Partners',
  'Enterprises', 'Co', 'Services'
];

export function generateFirstName(): string {
  return FIRST_NAMES[randInt(0, FIRST_NAMES.length - 1)];
}

export function generateLastName(): string {
  return LAST_NAMES[randInt(0, LAST_NAMES.length - 1)];
}

export function generatePayeeName(): string {
  const a = PAYEE_FIRST[randInt(0, PAYEE_FIRST.length - 1)];
  const b = PAYEE_LAST[randInt(0, PAYEE_LAST.length - 1)];
  return `${a} ${b} ${randInt(100, 999)}`;
}

export function generateStreet(): string {
  return `${randInt(100, 9999)} ${STREETS[randInt(0, STREETS.length - 1)]}`;
}

export function generateCity(): string {
  return CITIES[randInt(0, CITIES.length - 1)];
}

export function generateState(): string {
  return STATES[randInt(0, STATES.length - 1)];
}

export function generateZip(): string {
  return String(randInt(10000, 99999));
}

export function generatePhone(): string {
  return `555${randInt(1000000, 9999999)}`;
}

export function generateSsn(): string {
  return `${randInt(100, 999)}-${randInt(10, 99)}-${randInt(1000, 9999)}`;
}

export function generateAddress(): {
  street: string;
  city: string;
  state: string;
  zipCode: string;
} {
  return {
    street: generateStreet(),
    city: generateCity(),
    state: generateState(),
    zipCode: generateZip()
  };
}

export function generatePassword(): string {
  // 12 chars, easy to type, deterministic-ish structure
  return `Pw!${randInt(1000, 9999)}x${randInt(100, 999)}`;
}
