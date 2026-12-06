/**
 * Shared wording for privacy requests about a story's teller, someone's
 * words, or a source. Used by the public /privacy page and by the "Told by"
 * help (TellerPrivacyHelp) so both say the same thing.
 */

export const PRIVACY_CONTACT_EMAIL = 'support@mosaiclife.me';

export const PRIVACY_REQUESTS_ANCHOR = 'privacy-requests';

export const PRIVACY_REQUESTS_PATH = `/privacy#${PRIVACY_REQUESTS_ANCHOR}`;

export interface PrivacyRequestChoice {
  id: 'byline' | 'redaction' | 'withdrawal';
  title: string;
  description: string;
}

export const PRIVACY_REQUEST_CHOICES: readonly PrivacyRequestChoice[] = [
  {
    id: 'byline',
    title: 'Correct or remove a byline',
    description:
      'Your name appears as the person who told a story, and it is wrong or you would rather it did not.',
  },
  {
    id: 'redaction',
    title: 'Redact words',
    description:
      'Something you said is in a story and you would like particular words taken out.',
  },
  {
    id: 'withdrawal',
    title: 'Withdraw a source',
    description:
      'Something you shared, such as an interview or a recording, should no longer be used as a source.',
  },
];

export const PRIVACY_REQUEST_INTRO =
  'You do not need an account, and you do not need a link to the story. Write to us and tell us what you would like.';

/** How a request is handled. Each line is a promise support keeps. */
export const PRIVACY_REQUEST_PROCESS: readonly string[] = [
  'Support first checks privately who you are and how you are connected to the material. Until that is done, we will not confirm or describe anything that is private.',
  'We then look at the other people whose words or work are part of the same story, because their contributions matter too.',
  'We reply to you privately with the outcome.',
  'Sending a request does not give you access to any story and does not change any content.',
];

export const TELLER_HELP_SUMMARY =
  'If your name is shown as the teller and you would like it corrected or removed, or you would like words redacted or a source withdrawn, you can ask us. You do not need an account or a story link.';
