import { request, APIRequestContext } from '@playwright/test';
import { ENV } from '../../utils/env';

/**
 * Simple singleton HTTP client using Playwright's APIRequestContext.
 * It is configured with the base API URL and JSON headers.
 */
export class HttpClient {
  private static instance: APIRequestContext | null = null;

  /**
   * Returns a shared APIRequestContext instance. The first call creates the context.
   */
  static async getInstance(): Promise<APIRequestContext> {
    if (!HttpClient.instance) {
      HttpClient.instance = await request.newContext({
        baseURL: ENV.API_BASE_URL,
        extraHTTPHeaders: {
          'Content-Type': 'application/json',
        },
      });
    }
    return HttpClient.instance;
  }
}
