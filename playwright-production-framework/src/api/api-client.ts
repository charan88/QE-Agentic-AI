import type {
  APIRequestContext,
  APIResponse,
} from '@playwright/test';
import type { EnvironmentConfig } from '../config/environment.js';

export type HttpMethod = 'DELETE' | 'GET' | 'PATCH' | 'POST' | 'PUT';

type RequestOptions = NonNullable<Parameters<APIRequestContext['fetch']>[1]>;

export interface ApiRequestOptions
  extends Omit<RequestOptions, 'data' | 'form' | 'method'> {
  data?: unknown;
  form?: Record<string, string>;
}

export class ApiRequestError extends Error {
  public readonly status: number;
  public readonly method: HttpMethod;
  public readonly endpoint: string;
  public readonly responseBody: string;

  public constructor(
    method: HttpMethod,
    endpoint: string,
    response: APIResponse,
    responseBody: string,
  ) {
    super(
      `${method} ${endpoint} failed with ${response.status()} ${response.statusText()}`,
    );
    this.name = 'ApiRequestError';
    this.status = response.status();
    this.method = method;
    this.endpoint = endpoint;
    this.responseBody = responseBody;
  }
}

export class ApiClient {
  public constructor(
    private readonly request: APIRequestContext,
    private readonly environment: EnvironmentConfig,
  ) {}

  public get baseURL(): string {
    return this.environment.baseURL;
  }

  public async get<T>(
    endpoint: string,
    options: ApiRequestOptions = {},
  ): Promise<T> {
    return this.send<T>('GET', endpoint, options);
  }

  public async post<T>(
    endpoint: string,
    data?: unknown,
    options: ApiRequestOptions = {},
  ): Promise<T> {
    return this.send<T>('POST', endpoint, { ...options, data });
  }

  public async put<T>(
    endpoint: string,
    data?: unknown,
    options: ApiRequestOptions = {},
  ): Promise<T> {
    return this.send<T>('PUT', endpoint, { ...options, data });
  }

  public async patch<T>(
    endpoint: string,
    data?: unknown,
    options: ApiRequestOptions = {},
  ): Promise<T> {
    return this.send<T>('PATCH', endpoint, { ...options, data });
  }

  public async delete<T>(
    endpoint: string,
    options: ApiRequestOptions = {},
  ): Promise<T> {
    return this.send<T>('DELETE', endpoint, options);
  }

  private async send<T>(
    method: HttpMethod,
    endpoint: string,
    options: ApiRequestOptions,
  ): Promise<T> {
    const normalizedEndpoint = this.normalizeEndpoint(endpoint);
    const response = await this.request.fetch(normalizedEndpoint, {
      ...options,
      method,
    } as Parameters<APIRequestContext['fetch']>[1]);

    if (!response.ok()) {
      const responseBody = await response.text();
      throw new ApiRequestError(
        method,
        normalizedEndpoint,
        response,
        responseBody,
      );
    }

    if (response.status() === 204) {
      return undefined as T;
    }

    const contentType = response.headers()['content-type'] ?? '';
    if (!contentType.toLowerCase().includes('application/json')) {
      return (await response.text()) as T;
    }

    return (await response.json()) as T;
  }

  private normalizeEndpoint(endpoint: string): string {
    const value = endpoint.trim();
    if (!value) {
      throw new Error('API endpoint cannot be empty.');
    }

    let parsed: URL;
    try {
      parsed = new URL(value, this.environment.baseURL);
    } catch {
      throw new Error(`Invalid API endpoint: ${endpoint}`);
    }

    const base = new URL(this.environment.baseURL);
    if (parsed.origin !== base.origin) {
      throw new Error('API endpoints must be relative to the configured environment.');
    }

    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  }
}