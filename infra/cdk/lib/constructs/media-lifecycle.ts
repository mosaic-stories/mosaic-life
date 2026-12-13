import * as cdk from 'aws-cdk-lib';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as s3 from 'aws-cdk-lib/aws-s3';
import * as cr from 'aws-cdk-lib/custom-resources';
import { Construct } from 'constructs';

export const multipartCleanup: s3.LifecycleRule = {
  id: 'MosaicAbortIncompleteUploads',
  enabled: true,
  abortIncompleteMultipartUploadAfter: cdk.Duration.days(7),
};

// The production bucket is imported. S3 replaces the entire lifecycle document
// on PUT, so read and preserve the other rules and the transition size default.
export function configureImportedMedia(scope: Construct, bucket: s3.IBucket) {
  const handler = new lambda.Function(scope, 'MediaLifecycleHandler', {
    runtime: lambda.Runtime.NODEJS_22_X,
    handler: 'index.handler',
    timeout: cdk.Duration.seconds(60),
    code: lambda.Code.fromInline(`
      const { S3Client, GetBucketLifecycleConfigurationCommand, PutBucketLifecycleConfigurationCommand,
              DeleteBucketLifecycleCommand } = require('@aws-sdk/client-s3');
      const client = new S3Client({});
      exports.handler = async event => {
        const { Bucket, ID, DaysAfterInitiation } = event.ResourceProperties;
        const result = { PhysicalResourceId: Bucket + '/' + ID };
        let config = {};
        try {
          config = await client.send(new GetBucketLifecycleConfigurationCommand({ Bucket }));
        } catch (error) {
          if (error.name !== 'NoSuchLifecycleConfiguration') throw error;
        }
        const existing = config.Rules || [];
        const Rules = existing.filter(rule => rule.ID !== ID);
        if (event.RequestType === 'Delete') {
          if (Rules.length === existing.length) return result;
        } else {
          Rules.push({ ID, Filter: { Prefix: '' }, Status: 'Enabled',
            AbortIncompleteMultipartUpload: { DaysAfterInitiation: Number(DaysAfterInitiation) } });
        }
        await client.send(Rules.length ? new PutBucketLifecycleConfigurationCommand({
          Bucket, LifecycleConfiguration: { Rules },
          TransitionDefaultMinimumObjectSize: config.TransitionDefaultMinimumObjectSize,
        }) : new DeleteBucketLifecycleCommand({ Bucket }));
        return result;
      };
    `),
  });
  // DeleteBucketLifecycle is authorised by s3:PutLifecycleConfiguration; S3 has no
  // separate s3:DeleteLifecycleConfiguration action.
  handler.addToRolePolicy(new iam.PolicyStatement({
    actions: ['s3:GetLifecycleConfiguration', 's3:PutLifecycleConfiguration'],
    resources: [bucket.bucketArn],
  }));
  const provider = new cr.Provider(scope, 'MediaLifecycleProvider', { onEventHandler: handler });
  new cdk.CustomResource(scope, 'MediaUploadLifecycle', {
    serviceToken: provider.serviceToken,
    properties: {
      Bucket: bucket.bucketName,
      ID: multipartCleanup.id,
      DaysAfterInitiation: multipartCleanup.abortIncompleteMultipartUploadAfter?.toDays(),
    },
  });
}
