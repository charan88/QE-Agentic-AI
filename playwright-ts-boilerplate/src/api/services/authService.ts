import { HttpClient } from '@api/clients/httpClient';
import { LoginRequest, LoginResponse } from '@api/models/auth.types';

/**
 * Service object for authentication related API calls.
 */
export class AuthService {
  /**
   * Performs login via the API.
   * @param payload login credentials
   */
  static async login(payload: LoginRequest): Promise<LoginResponse> {
    const client = await HttpClient.getInstance();
    const response = await client.post('/login', {
      data: payload,
    });
    const body = await response.json();
    return body as LoginResponse;
  }
}
