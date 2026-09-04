import type { TestUser } from '../data/user-factory.js';
import type { ApiClient } from './api-client.js';

export interface DemoStatus {
  status: string;
  service?: string;
}

export interface DemoUser extends TestUser {
  createdAt?: string;
}

export interface DemoUsersResponse {
  users: DemoUser[];
}

export interface CreateDemoUserResponse {
  user: DemoUser;
}

export class DemoClient {
  public constructor(private readonly api: ApiClient) {}

  public async status(): Promise<DemoStatus> {
    return this.api.get<DemoStatus>('/api/status');
  }

  public async listUsers(): Promise<DemoUser[]> {
    const response = await this.api.get<DemoUsersResponse | DemoUser[]>(
      '/api/users',
    );
    return Array.isArray(response) ? response : response.users;
  }

  public async createUser(user: TestUser): Promise<DemoUser> {
    const response = await this.api.post<
      CreateDemoUserResponse | DemoUser
    >('/api/users', user);

    return 'user' in response ? response.user : response;
  }

  public async getUser(id: string): Promise<DemoUser> {
    return this.api.get<DemoUser>(`/api/users/${encodeURIComponent(id)}`);
  }
}