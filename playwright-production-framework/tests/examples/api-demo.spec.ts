import { test, expect } from '../../src/fixtures/test-fixtures.js';

test.describe('offline demo API @smoke @regression', () => {
  test('creates and retrieves deterministic user data', async ({
    demoClient,
    testData,
  }) => {
    const status = await demoClient.status();

    expect(status.status).toBe('online');

    const createdUser = await demoClient.createUser(testData.user);
    expect(createdUser).toMatchObject({ ...testData.user });

    const retrievedUser = await demoClient.getUser(testData.user.id);
    expect(retrievedUser).toMatchObject({ ...testData.user });

    const users = await demoClient.listUsers();
    expect(users).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          id: testData.user.id,
          email: testData.user.email,
          name: testData.user.name,
        }),
      ]),
    );
  });
});