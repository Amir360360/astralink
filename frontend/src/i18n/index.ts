/**
 * Internationalisation: English and Persian.
 *
 * Deliberately a plain object rather than a runtime i18n framework. Two locales with
 * a few hundred strings does not justify the bundle cost, and a typed dictionary
 * means a missing key is a TypeScript error rather than a `[object Object]` shipped
 * to production.
 *
 * Formatting goes through `Intl` with the active locale and the user's timezone, so
 * Persian users get Persian digits and correctly ordered dates without special-casing.
 */

export const LOCALES = ["en", "fa"] as const;
export type Locale = (typeof LOCALES)[number];

export const RTL_LOCALES: Locale[] = ["fa"];

export function isRtl(locale: Locale): boolean {
  return RTL_LOCALES.includes(locale);
}

export function dir(locale: Locale): "ltr" | "rtl" {
  return isRtl(locale) ? "rtl" : "ltr";
}

const en = {
  // navigation
  "nav.home": "Home",
  "nav.explore": "Explore",
  "nav.reels": "Reels",
  "nav.chats": "Chats",
  "nav.profile": "Profile",
  "nav.notifications": "Notifications",
  "nav.settings": "Settings",
  "nav.saved": "Saved",
  "nav.insights": "Insights",
  "nav.search": "Search",
  "nav.back": "Back",

  // auth
  "auth.signIn": "Sign in",
  "auth.signUp": "Create account",
  "auth.identifier": "Username, email or phone",
  "auth.password": "Password",
  "auth.username": "Username",
  "auth.email": "Email",
  "auth.displayName": "Name",
  "auth.forgot": "Forgot your password?",
  "auth.noAccount": "No account yet?",
  "auth.haveAccount": "Already have an account?",
  "auth.mfaTitle": "Two-factor authentication",
  "auth.mfaHint": "Enter the 6-digit code from your authenticator app",
  "auth.mfaRecovery": "Use a recovery code instead",
  "auth.verifyTitle": "Check your email",
  "auth.verifyHint": "We sent a 6-digit code to {destination}",
  "auth.resend": "Send a new code",
  "auth.signOut": "Sign out",
  "auth.signOutAll": "Sign out of all devices",

  // feed
  "feed.title": "Home",
  "feed.empty": "Your feed is quiet",
  "feed.emptyHint": "Follow a few accounts and their posts will appear here.",
  "feed.following": "Following",
  "feed.forYou": "For you",
  "feed.refresh": "Pull to refresh",
  "feed.newPosts": "New posts",

  // posts
  "post.like": "Like",
  "post.unlike": "Remove like",
  "post.comment": "Comment",
  "post.share": "Share",
  "post.save": "Save",
  "post.unsave": "Remove from saved",
  "post.likes": "{count, plural, one {# like} other {# likes}}",
  "post.comments": "{count, plural, one {# comment} other {# comments}}",
  "post.viewAllComments": "View all {count} comments",
  "post.addComment": "Add a comment…",
  "post.postComment": "Post",
  "post.edited": "Edited",
  "post.pinned": "Pinned",
  "post.sponsored": "Sponsored",
  "post.sensitive": "Sensitive content",
  "post.sensitiveShow": "Show anyway",
  "post.translate": "See translation",
  "post.report": "Report",
  "post.delete": "Delete",
  "post.edit": "Edit",
  "post.copyLink": "Copy link",
  "post.altText": "Image description",
  "post.altRequired": "Add a description so everyone can enjoy this",

  // composer
  "composer.title": "New post",
  "composer.caption": "Write a caption…",
  "composer.location": "Add location",
  "composer.tagPeople": "Tag people",
  "composer.advanced": "Advanced settings",
  "composer.hideLikes": "Hide like count",
  "composer.disableComments": "Turn off commenting",
  "composer.schedule": "Schedule",
  "composer.publish": "Share",
  "composer.crop": "Crop",
  "composer.filters": "Filters",
  "composer.next": "Next",
  "composer.uploading": "Uploading {percent}%",
  "composer.processing": "Processing…",

  // stories
  "story.yours": "Your story",
  "story.add": "Add to story",
  "story.viewers": "{count, plural, one {# view} other {# views}}",
  "story.reply": "Send a message",
  "story.seenBy": "Seen by",
  "story.closeFriends": "Close friends",
  "story.highlights": "Highlights",
  "story.poll": "Poll",
  "story.question": "Ask me anything",

  // chats
  "chat.title": "Chats",
  "chat.new": "New message",
  "chat.search": "Search messages",
  "chat.typeMessage": "Message",
  "chat.send": "Send",
  "chat.typing": "typing…",
  "chat.typingMany": "{count} people are typing…",
  "chat.online": "Online",
  "chat.lastSeen": "Last seen {when}",
  "chat.you": "You",
  "chat.reply": "Reply",
  "chat.forward": "Forward",
  "chat.copy": "Copy",
  "chat.pin": "Pin",
  "chat.deleteForMe": "Delete for me",
  "chat.deleteForEveryone": "Delete for everyone",
  "chat.deleted": "This message was deleted",
  "chat.edited": "edited",
  "chat.forwardedFrom": "Forwarded from {name}",
  "chat.empty": "No messages yet",
  "chat.emptyHint": "Say hello.",
  "chat.archived": "Archived",
  "chat.muted": "Muted",
  "chat.slowMode": "Slow mode: {seconds}s",
  "chat.members": "{count, plural, one {# member} other {# members}}",
  "chat.subscribers": "{count, plural, one {# subscriber} other {# subscribers}}",
  "chat.joinChannel": "Join",
  "chat.leaveChannel": "Leave",
  "chat.adminOnly": "Only admins can post here",
  "chat.selfDestruct": "Messages disappear after {seconds}s",

  // notifications
  "notif.title": "Notifications",
  "notif.empty": "Nothing new",
  "notif.markAllRead": "Mark all as read",
  "notif.andOthers": "{name} and {count} others",
  "notif.follow": "started following you",
  "notif.like": "liked your post",
  "notif.comment": "commented on your post",
  "notif.mention": "mentioned you",

  // profile
  "profile.posts": "Posts",
  "profile.followers": "Followers",
  "profile.following": "Following",
  "profile.follow": "Follow",
  "profile.unfollow": "Following",
  "profile.requested": "Requested",
  "profile.message": "Message",
  "profile.editProfile": "Edit profile",
  "profile.shareProfile": "Share profile",
  "profile.private": "This account is private",
  "profile.privateHint": "Follow to see their photos and videos.",
  "profile.noPosts": "No posts yet",
  "profile.tagged": "Tagged",
  "profile.verified": "Verified",
  "profile.block": "Block",
  "profile.mute": "Mute",
  "profile.restrict": "Restrict",

  // settings
  "settings.title": "Settings",
  "settings.account": "Account",
  "settings.privacy": "Privacy",
  "settings.security": "Security",
  "settings.notifications": "Notifications",
  "settings.appearance": "Appearance",
  "settings.language": "Language",
  "settings.theme": "Theme",
  "settings.themeSystem": "Match system",
  "settings.themeLight": "Light",
  "settings.themeDark": "Dark",
  "settings.accentColour": "Accent colour",
  "settings.privateAccount": "Private account",
  "settings.privateAccountHint":
    "Only people you approve can see your posts, stories and followers.",
  "settings.activityStatus": "Show activity status",
  "settings.readReceipts": "Send read receipts",
  "settings.messageRequests": "Allow message requests from everyone",
  "settings.hideLikes": "Hide like counts",
  "settings.commentFilters": "Hidden words",
  "settings.twoFactor": "Two-factor authentication",
  "settings.sessions": "Signed-in devices",
  "settings.blocked": "Blocked accounts",
  "settings.muted": "Muted accounts",
  "settings.closeFriends": "Close friends",
  "settings.dataExport": "Download your data",
  "settings.deleteAccount": "Delete account",

  // search & explore
  "search.placeholder": "Search",
  "search.recent": "Recent",
  "search.clear": "Clear all",
  "search.people": "People",
  "search.tags": "Tags",
  "search.places": "Places",
  "search.noResults": "No results for “{query}”",
  "explore.trending": "Trending",
  "explore.suggested": "Suggested for you",
  "explore.seeAll": "See all",

  // states
  "state.loading": "Loading…",
  "state.offline": "You're offline",
  "state.offlineHint": "We'll send your messages when you're back.",
  "state.reconnecting": "Reconnecting…",
  "state.error": "Something went wrong",
  "state.retry": "Try again",
  "state.notFound": "Page not found",
  "state.notFoundHint": "That link may be broken or the page may have been removed.",
  "state.goHome": "Go home",
  "state.rateLimited": "Slow down a moment",
  "state.rateLimitedHint": "Try again in {seconds} seconds.",
  "state.pendingMessages": "{count} message(s) waiting to send",

  // generic
  "action.cancel": "Cancel",
  "action.done": "Done",
  "action.save": "Save",
  "action.confirm": "Confirm",
  "action.close": "Close",
  "action.more": "More",
  "action.copy": "Copy",
  "action.copied": "Copied",
  "action.undo": "Undo",

  // settings — sub-pages
  "settings.editProfile": "Edit profile",
  "settings.basics": "Basics",
  "settings.displayName": "Name",
  "settings.username": "Username",
  "settings.usernameHint": "Changing this breaks existing links to your profile.",
  "settings.bio": "Bio",
  "settings.pronouns": "Pronouns",
  "settings.location": "Location",
  "settings.links": "Links",
  "settings.linksHint": "Up to five. Shown on your profile.",
  "settings.linkTitle": "Label",
  "settings.linkUrl": "Address",
  "settings.addLink": "Add a link",
  "settings.removeLink": "Remove",
  "settings.changePhoto": "Change photo",
  "settings.uploading": "Uploading\u2026",
  "settings.photoHint": "Square images look best. Location data is stripped on upload.",
  "settings.avatarUpdated": "Photo updated",
  "settings.viewProfile": "View my profile",
  "settings.saved": "Saved",
  "settings.saveCount": "Save {count} {count, plural, one {change} other {changes}}",
  "settings.filterPeople": "Filter people",

  // settings — two-factor
  "settings.twoFactorOn": "Two-factor authentication is",
  "settings.twoFactorOnHint":
    "You will be asked for a code from your authenticator app each time you sign in.",
  "settings.twoFactorOff": "Your account is protected by a password alone.",
  "settings.twoFactorOffHint":
    "An authenticator app generates a new code every 30 seconds, so a stolen password is not enough on its own.",
  "settings.twoFactorEnable": "Turn on two-factor",
  "settings.twoFactorDisable": "Turn off two-factor",
  "settings.twoFactorStep1": "Add to your authenticator",
  "settings.twoFactorScan": "Add this secret to your authenticator app, then enter the code it shows.",
  "settings.twoFactorSecretHint": "Treat this like a password \u2014 anyone holding it can generate your codes.",
  "settings.twoFactorOpenApp": "Open in an authenticator app",
  "settings.twoFactorCode": "Six-digit code",
  "settings.recoveryCodes": "Recovery codes",
  "settings.recoveryCodesHint":
    "Shown once and never again \u2014 only their hashes are stored. Keep them somewhere you can reach without your phone.",
  "settings.recoveryCodesSaved": "I have saved these",

  // settings — devices
  "settings.sessionsHint": "Revoking a device signs it out immediately.",
  "settings.thisDevice": "This device",
  "settings.unknownDevice": "Unknown device",
  "settings.revoke": "Sign out",
  "settings.noSessions": "No other devices are signed in",

  // settings — blocked / muted / close friends
  "settings.unblock": "Unblock",
  "settings.unmute": "Unmute",
  "settings.blockedHint": "Blocked accounts cannot see your content, and you will not see theirs.",
  "settings.mutedHint": "Muted accounts stay followed \u2014 you simply stop seeing their posts and stories.",
  "settings.noBlocked": "Nobody is blocked",
  "settings.noBlockedHint": "Accounts you block will appear here.",
  "settings.noMuted": "Nobody is muted",
  "settings.noMutedHint": "Accounts you mute will appear here.",
  "settings.closeFriendsHint":
    "Only these people see posts and stories you share with close friends. They are never told.",
  "settings.closeFriendsCount": "{count} {count, plural, one {person} other {people}} selected",
  "settings.noCandidates": "Nobody to choose from yet",
  "settings.noCandidatesHint": "Close friends are picked from the people you follow.",

  // settings — push
  "settings.pushDevice": "This device",
  "settings.pushDeviceHint": "Push permission is per browser, so each device is separate.",
  "settings.pushEnable": "Push notifications",
  "settings.pushUnavailable": "This deployment has no push keys configured, so push cannot be enabled.",

  // notification groups, kinds and channels
  "notifGroup.social": "People",
  "notifGroup.content": "Your content",
  "notifGroup.messages": "Messages and calls",
  "notifGroup.money": "Earnings",
  "notifGroup.system": "Account and safety",
  "notifChannel.in_app": "In app",
  "notifChannel.push": "Push",
  "notifChannel.email": "Email",
  "notifKind.follow": "New followers",
  "notifKind.follow_request": "Follow requests",
  "notifKind.follow_accepted": "Follow requests accepted",
  "notifKind.like": "Likes",
  "notifKind.comment": "Comments",
  "notifKind.comment_reply": "Replies to your comments",
  "notifKind.comment_like": "Likes on your comments",
  "notifKind.mention": "Mentions",
  "notifKind.tag": "Tags",
  "notifKind.story_reaction": "Story reactions",
  "notifKind.story_mention": "Story mentions",
  "notifKind.message": "Direct messages",
  "notifKind.channel_post": "Channel posts",
  "notifKind.chat_invite": "Group invitations",
  "notifKind.join_request": "Requests to join",
  "notifKind.call_missed": "Missed calls",
  "notifKind.live_started": "Live streams starting",
  "notifKind.post_from_following": "Posts from people you follow",
  "notifKind.subscription": "Subscriptions",
  "notifKind.tip": "Tips",
  "notifKind.moderation": "Moderation decisions",
  "notifKind.announcement": "Announcements",

  // data export
  "export.included": "What you get",
  "export.profile": "Your profile, settings and login history",
  "export.posts": "Every post, reel, story and comment",
  "export.messages": "Your messages, per conversation",
  "export.social": "Who you follow, who follows you, blocks and mutes",
  "export.media": "Links to your uploaded photos and videos",
  "export.footnote":
    "Building the archive takes a while, so it is prepared in the background and emailed to you as a link.",
  "export.request": "Request my data",
  "export.queued": "Your export is being prepared.",
  "export.needsEmail": "Add and verify an email address first \u2014 that is where the link is sent.",

  // small words
  "common.on": "on",
  "common.off": "off",
  "time.now": "now",
  "time.justNow": "just now",
} as const;

export type MessageKey = keyof typeof en;

const fa: Record<MessageKey, string> = {
  "nav.home": "خانه",
  "nav.explore": "کاوش",
  "nav.reels": "ریلز",
  "nav.chats": "گفتگوها",
  "nav.profile": "پروفایل",
  "nav.notifications": "اعلان‌ها",
  "nav.settings": "تنظیمات",
  "nav.saved": "ذخیره‌شده",
  "nav.insights": "آمار",
  "nav.search": "جست‌وجو",
  "nav.back": "بازگشت",

  "auth.signIn": "ورود",
  "auth.signUp": "ساخت حساب",
  "auth.identifier": "نام کاربری، ایمیل یا شماره",
  "auth.password": "گذرواژه",
  "auth.username": "نام کاربری",
  "auth.email": "ایمیل",
  "auth.displayName": "نام",
  "auth.forgot": "گذرواژه را فراموش کرده‌اید؟",
  "auth.noAccount": "حساب ندارید؟",
  "auth.haveAccount": "حساب دارید؟",
  "auth.mfaTitle": "ورود دو مرحله‌ای",
  "auth.mfaHint": "کد شش‌رقمی برنامه احرازِ هویت را وارد کنید",
  "auth.mfaRecovery": "استفاده از کد بازیابی",
  "auth.verifyTitle": "ایمیل خود را بررسی کنید",
  "auth.verifyHint": "کد شش‌رقمی به {destination} فرستادیم",
  "auth.resend": "ارسال کد تازه",
  "auth.signOut": "خروج",
  "auth.signOutAll": "خروج از همه دستگاه‌ها",

  "feed.title": "خانه",
  "feed.empty": "فید شما خالی است",
  "feed.emptyHint": "چند حساب را دنبال کنید تا پست‌هایشان این‌جا بیاید.",
  "feed.following": "دنبال‌شده‌ها",
  "feed.forYou": "برای شما",
  "feed.refresh": "برای تازه‌سازی بکشید",
  "feed.newPosts": "پست‌های تازه",

  "post.like": "پسندیدن",
  "post.unlike": "برداشتن پسند",
  "post.comment": "نظر",
  "post.share": "هم‌رسانی",
  "post.save": "ذخیره",
  "post.unsave": "حذف از ذخیره‌ها",
  "post.likes": "{count} پسند",
  "post.comments": "{count} نظر",
  "post.viewAllComments": "دیدن همه {count} نظر",
  "post.addComment": "نظری بنویسید…",
  "post.postComment": "ارسال",
  "post.edited": "ویرایش‌شده",
  "post.pinned": "سنجاق‌شده",
  "post.sponsored": "تبلیغ",
  "post.sensitive": "محتوای حساس",
  "post.sensitiveShow": "با این حال نشان بده",
  "post.translate": "دیدن ترجمه",
  "post.report": "گزارش",
  "post.delete": "حذف",
  "post.edit": "ویرایش",
  "post.copyLink": "کپی پیوند",
  "post.altText": "توضیح تصویر",
  "post.altRequired": "توضیحی بنویسید تا همه بتوانند از آن لذت ببرند",

  "composer.title": "پست تازه",
  "composer.caption": "متنی بنویسید…",
  "composer.location": "افزودن موقعیت",
  "composer.tagPeople": "تگ کردن افراد",
  "composer.advanced": "تنظیمات پیشرفته",
  "composer.hideLikes": "پنهان‌کردن تعداد پسندها",
  "composer.disableComments": "بستن نظرها",
  "composer.schedule": "زمان‌بندی",
  "composer.publish": "هم‌رسانی",
  "composer.crop": "برش",
  "composer.filters": "فیلترها",
  "composer.next": "بعدی",
  "composer.uploading": "بارگذاری {percent}٪",
  "composer.processing": "در حال پردازش…",

  "story.yours": "استوری شما",
  "story.add": "افزودن به استوری",
  "story.viewers": "{count} بازدید",
  "story.reply": "ارسال پیام",
  "story.seenBy": "دیده‌شده توسط",
  "story.closeFriends": "دوستان نزدیک",
  "story.highlights": "هایلایت‌ها",
  "story.poll": "نظرسنجی",
  "story.question": "هر چیزی بپرس",

  "chat.title": "گفتگوها",
  "chat.new": "پیام تازه",
  "chat.search": "جست‌وجوی پیام‌ها",
  "chat.typeMessage": "پیام",
  "chat.send": "ارسال",
  "chat.typing": "در حال نوشتن…",
  "chat.typingMany": "{count} نفر می‌نویسند…",
  "chat.online": "آنلاین",
  "chat.lastSeen": "آخرین بازدید {when}",
  "chat.you": "شما",
  "chat.reply": "پاسخ",
  "chat.forward": "هدایت",
  "chat.copy": "کپی",
  "chat.pin": "سنجاق",
  "chat.deleteForMe": "حذف برای من",
  "chat.deleteForEveryone": "حذف برای همه",
  "chat.deleted": "این پیام حذف شد",
  "chat.edited": "ویرایش‌شده",
  "chat.forwardedFrom": "هدایت‌شده از {name}",
  "chat.empty": "هنوز پیامی نیست",
  "chat.emptyHint": "سلام کنید.",
  "chat.archived": "بایگانی",
  "chat.muted": "بی‌صدا",
  "chat.slowMode": "حالت آهسته: {seconds} ثانیه",
  "chat.members": "{count} عضو",
  "chat.subscribers": "{count} مشترک",
  "chat.joinChannel": "عضویت",
  "chat.leaveChannel": "ترک",
  "chat.adminOnly": "تنها مدیران می‌توانند این‌جا بنویسند",
  "chat.selfDestruct": "پیام‌ها پس از {seconds} ثانیه محو می‌شوند",

  "notif.title": "اعلان‌ها",
  "notif.empty": "چیز تازه‌ای نیست",
  "notif.markAllRead": "خواندن همه",
  "notif.andOthers": "{name} و {count} نفر دیگر",
  "notif.follow": "شما را دنبال کرد",
  "notif.like": "پست شما را پسندید",
  "notif.comment": "روی پست شما نظر داد",
  "notif.mention": "شما را نام برد",

  "profile.posts": "پست‌ها",
  "profile.followers": "دنبال‌کننده",
  "profile.following": "دنبال‌شده",
  "profile.follow": "دنبال کردن",
  "profile.unfollow": "دنبال می‌کنید",
  "profile.requested": "درخواست‌شده",
  "profile.message": "پیام",
  "profile.editProfile": "ویرایش پروفایل",
  "profile.shareProfile": "هم‌رسانی پروفایل",
  "profile.private": "این حساب خصوصی است",
  "profile.privateHint": "برای دیدن عکس‌ها و ویدیوها دنبال کنید.",
  "profile.noPosts": "هنوز پستی نیست",
  "profile.tagged": "تگ‌شده",
  "profile.verified": "تأیید‌شده",
  "profile.block": "بلاک",
  "profile.mute": "بی‌صدا",
  "profile.restrict": "محدود کردن",

  "settings.title": "تنظیمات",
  "settings.account": "حساب",
  "settings.privacy": "خلوت",
  "settings.security": "امنیت",
  "settings.notifications": "اعلان‌ها",
  "settings.appearance": "ظاهر",
  "settings.language": "زبان",
  "settings.theme": "پوسته",
  "settings.themeSystem": "مطابق سیستم",
  "settings.themeLight": "روشن",
  "settings.themeDark": "تاریک",
  "settings.accentColour": "رنگ تأکیدی",
  "settings.privateAccount": "حساب خصوصی",
  "settings.privateAccountHint":
    "تنها کسانی که تأیید کنید می‌توانند پست‌ها، استوری‌ها و دنبال‌کنندگان شما را ببینند.",
  "settings.activityStatus": "نمایش وضعیت فعالیت",
  "settings.readReceipts": "ارسال رسید خواندن",
  "settings.messageRequests": "اجازه پیام از همه",
  "settings.hideLikes": "پنهان‌کردن تعداد پسندها",
  "settings.commentFilters": "واژه‌های پنهان",
  "settings.twoFactor": "ورود دو مرحله‌ای",
  "settings.sessions": "دستگاه‌های وارد‌شده",
  "settings.blocked": "حساب‌های بلاک‌شده",
  "settings.muted": "حساب‌های بی‌صدا",
  "settings.closeFriends": "دوستان نزدیک",
  "settings.dataExport": "دریافت داده‌های شما",
  "settings.deleteAccount": "حذف حساب",

  "search.placeholder": "جست‌وجو",
  "search.recent": "اخیر",
  "search.clear": "پاک‌کردن همه",
  "search.people": "افراد",
  "search.tags": "هشتگ‌ها",
  "search.places": "مکان‌ها",
  "search.noResults": "نتیجه‌ای برای «{query}» نیست",
  "explore.trending": "پرطرفدار",
  "explore.suggested": "پیشنهاد برای شما",
  "explore.seeAll": "دیدن همه",

  "state.loading": "در حال بارگذاری…",
  "state.offline": "آفلاین هستید",
  "state.offlineHint": "پیام‌هایتان را وقتی برگشتید می‌فرستیم.",
  "state.reconnecting": "در حال اتصال دوباره…",
  "state.error": "خطایی رخ داد",
  "state.retry": "تلاش دوباره",
  "state.notFound": "صفحه پیدا نشد",
  "state.notFoundHint": "این پیوند شاید خراب باشد یا صفحه حذف شده باشد.",
  "state.goHome": "رفتن به خانه",
  "state.rateLimited": "کمی آرام‌تر",
  "state.rateLimitedHint": "{seconds} ثانیه دیگر تلاش کنید.",
  "state.pendingMessages": "{count} پیام در انتظار ارسال",

  "action.cancel": "لغو",
  "action.done": "انجام شد",
  "action.save": "ذخیره",
  "action.confirm": "تأیید",
  "action.close": "بستن",
  "action.more": "بیشتر",
  "action.copy": "کپی",
  "action.copied": "کپی شد",
  "action.undo": "بازگردانی",
  "time.now": "اکنون",
  "time.justNow": "همین حالا",

  // settings — sub-pages
  "settings.editProfile": "ویرایش نمایه",
  "settings.basics": "پایه",
  "settings.displayName": "نام",
  "settings.username": "نام کاربری",
  "settings.usernameHint": "تغییر آن پیوندهای موجود به نمایه شما را می‌شکند.",
  "settings.bio": "درباره",
  "settings.pronouns": "ضمایر",
  "settings.location": "مکان",
  "settings.links": "پیوندها",
  "settings.linksHint": "تا پنج مورد. روی نمایه شما دیده می‌شوند.",
  "settings.linkTitle": "برچسب",
  "settings.linkUrl": "نشانی",
  "settings.addLink": "افزودن پیوند",
  "settings.removeLink": "حذف",
  "settings.changePhoto": "تغییر عکس",
  "settings.uploading": "در حال بارگذاری…",
  "settings.photoHint": "عکس‌های مربعی بهتر دیده می‌شوند. داده مکانی هنگام بارگذاری حذف می‌شود.",
  "settings.avatarUpdated": "عکس به‌روز شد",
  "settings.viewProfile": "دیدن نمایه من",
  "settings.saved": "ذخیره شد",
  "settings.saveCount": "ذخیره {count} تغییر",
  "settings.filterPeople": "پالایش افراد",

  // settings — two-factor
  "settings.twoFactorOn": "ورود دومرحله‌ای",
  "settings.twoFactorOnHint": "هر بار که وارد می‌شوید، کدی از برنامه احتمال‌سنج شما خواسته می‌شود.",
  "settings.twoFactorOff": "حساب شما تنها با گذرواژه محافظت می‌شود.",
  "settings.twoFactorOffHint":
    "برنامه احتمال‌سنج هر ۳۰ ثانیه کد تازه می‌سازد، پس گذرواژه دزدیده‌شده به‌تنهایی کافی نیست.",
  "settings.twoFactorEnable": "روشن کردن ورود دومرحله‌ای",
  "settings.twoFactorDisable": "خاموش کردن ورود دومرحله‌ای",
  "settings.twoFactorStep1": "افزودن به برنامه احتمال‌سنج",
  "settings.twoFactorScan": "این رمز را به برنامه احتمال‌سنج بیفزایید، سپس کدی که نشان می‌دهد را وارد کنید.",
  "settings.twoFactorSecretHint": "با آن مانند گذرواژه رفتار کنید — هر کس آن را داشته باشد می‌تواند کدهای شما را بسازد.",
  "settings.twoFactorOpenApp": "گشودن در برنامه احتمال‌سنج",
  "settings.twoFactorCode": "کد شش‌رقمی",
  "settings.recoveryCodes": "کدهای بازیابی",
  "settings.recoveryCodesHint":
    "یک بار نشان داده می‌شوند و دیگر هرگز — تنها درهم‌سازی آنها نگه داشته می‌شود. جایی نگه دارید که بدون گوشی هم به آن برسید.",
  "settings.recoveryCodesSaved": "این‌ها را ذخیره کردم",

  // settings — devices
  "settings.sessionsHint": "لغو یک دستگاه بی‌درنگ آن را خارج می‌کند.",
  "settings.thisDevice": "همین دستگاه",
  "settings.unknownDevice": "دستگاه ناشناس",
  "settings.revoke": "خروج",
  "settings.noSessions": "دستگاه دیگری وارد نشده است",

  // settings — blocked / muted / close friends
  "settings.unblock": "رفع مسدودی",
  "settings.unmute": "رفع بی‌صدایی",
  "settings.blockedHint": "حساب‌های مسدود محتوای شما را نمی‌بینند و شما هم محتوای آنها را نمی‌بینید.",
  "settings.mutedHint": "حساب‌های بی‌صدا همچنان دنبال می‌شوند — تنها نوشته‌ها و استوری‌هایشان را نمی‌بینید.",
  "settings.noBlocked": "کسی مسدود نشده است",
  "settings.noBlockedHint": "حساب‌هایی که مسدود کنید اینجا دیده می‌شوند.",
  "settings.noMuted": "کسی بی‌صدا نشده است",
  "settings.noMutedHint": "حساب‌هایی که بی‌صدا کنید اینجا دیده می‌شوند.",
  "settings.closeFriendsHint":
    "تنها این افراد نوشته‌ها و استوری‌هایی را که با دوستان نزدیک هم‌رسانی می‌کنید می‌بینند. هرگز به آنها گفته نمی‌شود.",
  "settings.closeFriendsCount": "{count} نفر برگزیده",
  "settings.noCandidates": "هنوز کسی برای گزینش نیست",
  "settings.noCandidatesHint": "دوستان نزدیک از میان کسانی که دنبال می‌کنید برگزیده می‌شوند.",

  // settings — push
  "settings.pushDevice": "همین دستگاه",
  "settings.pushDeviceHint": "اجازه آگاه‌سازی برای هر مرورگر جداست، پس هر دستگاه مستقل است.",
  "settings.pushEnable": "آگاه‌سازی فشاری",
  "settings.pushUnavailable": "این استقرار کلید فشاری ندارد، پس آگاه‌سازی فشاری روشن نمی‌شود.",

  // notification groups, kinds and channels
  "notifGroup.social": "افراد",
  "notifGroup.content": "محتوای شما",
  "notifGroup.messages": "پیام‌ها و تماس‌ها",
  "notifGroup.money": "درآمد",
  "notifGroup.system": "حساب و ایمنی",
  "notifChannel.in_app": "درون برنامه",
  "notifChannel.push": "فشاری",
  "notifChannel.email": "رایانامه",
  "notifKind.follow": "دنبال‌کننده تازه",
  "notifKind.follow_request": "درخواست دنبال کردن",
  "notifKind.follow_accepted": "پذیرش درخواست دنبال کردن",
  "notifKind.like": "پسندها",
  "notifKind.comment": "دیدگاه‌ها",
  "notifKind.comment_reply": "پاسخ به دیدگاه‌های شما",
  "notifKind.comment_like": "پسند دیدگاه‌های شما",
  "notifKind.mention": "نام‌بردن‌ها",
  "notifKind.tag": "برچسب‌ها",
  "notifKind.story_reaction": "واکنش به استوری",
  "notifKind.story_mention": "نام‌بردن در استوری",
  "notifKind.message": "پیام‌های مستقیم",
  "notifKind.channel_post": "نوشته‌های کانال",
  "notifKind.chat_invite": "دعوت به گروه",
  "notifKind.join_request": "درخواست پیوستن",
  "notifKind.call_missed": "تماس‌های بی‌پاسخ",
  "notifKind.live_started": "آغاز پخش زنده",
  "notifKind.post_from_following": "نوشته‌های کسانی که دنبال می‌کنید",
  "notifKind.subscription": "اشتراک‌ها",
  "notifKind.tip": "انعام‌ها",
  "notifKind.moderation": "تصمیم‌های نظارتی",
  "notifKind.announcement": "اعلان‌ها",

  // data export
  "export.included": "چه چیزی می‌گیرید",
  "export.profile": "نمایه، تنظیمات و تاریخ ورودهای شما",
  "export.posts": "همه نوشته‌ها، ریلزها، استوری‌ها و دیدگاه‌ها",
  "export.messages": "پیام‌های شما، به تفکیک گفتگو",
  "export.social": "کسانی که دنبال می‌کنید، دنبال‌کنندگان، مسدودها و بی‌صداها",
  "export.media": "پیوند عکس‌ها و ویدیوهای بارگذاری‌شده شما",
  "export.footnote":
    "ساختن بایگانی زمان می‌برد، پس در پس‌زمینه آماده و پیوند آن برایتان رایانامه می‌شود.",
  "export.request": "درخواست داده‌های من",
  "export.queued": "بایگانی شما در حال آماده‌سازی است.",
  "export.needsEmail": "نخست نشانی رایانامه بیفزایید و تأیید کنید — پیوند به آنجا فرستاده می‌شود.",

  // small words
  "common.on": "روشن",
  "common.off": "خاموش",
};

export const messages: Record<Locale, Record<MessageKey, string>> = { en, fa };

/**
 * Translate with `{placeholder}` interpolation and minimal ICU plural support.
 *
 * A full ICU parser is not worth ~40 KB for two locales; this handles the
 * `{count, plural, one {…} other {…}}` form, which covers every plural in the app.
 */
export function translate(
  locale: Locale,
  key: MessageKey,
  values: Record<string, string | number> = {},
): string {
  const template = messages[locale]?.[key] ?? messages.en[key] ?? key;

  const withPlurals = template.replace(
    /\{(\w+),\s*plural,\s*one\s*\{([^}]*)\}\s*other\s*\{([^}]*)\}\}/g,
    (_match, name: string, one: string, other: string) => {
      const count = Number(values[name] ?? 0);
      const form = new Intl.PluralRules(locale).select(count);
      return (form === "one" ? one : other).replace("#", formatNumber(locale, count));
    },
  );

  return withPlurals.replace(/\{(\w+)\}/g, (_match, name: string) => {
    const value = values[name];
    if (value === undefined) return `{${name}}`;
    return typeof value === "number" ? formatNumber(locale, value) : String(value);
  });
}

/* ------------------------------------------------------------------ formatting */
export function formatNumber(locale: Locale, value: number): string {
  return new Intl.NumberFormat(locale).format(value);
}

/** Compact counts: 12.4K rather than 12,431 — and Persian digits under `fa`. */
export function formatCompact(locale: Locale, value: number): string {
  return new Intl.NumberFormat(locale, { notation: "compact", maximumFractionDigits: 1 }).format(
    value,
  );
}

export function formatDate(locale: Locale, iso: string, timeZone?: string): string {
  return new Intl.DateTimeFormat(locale, {
    dateStyle: "medium",
    timeZone,
  }).format(new Date(iso));
}

export function formatTime(locale: Locale, iso: string, timeZone?: string): string {
  return new Intl.DateTimeFormat(locale, {
    hour: "2-digit",
    minute: "2-digit",
    timeZone,
  }).format(new Date(iso));
}

/**
 * Relative time via `Intl.RelativeTimeFormat` rather than a hand-rolled ladder — it
 * gets the plural rules right for both locales for free.
 */
export function formatRelative(locale: Locale, iso: string): string {
  const seconds = (Date.now() - new Date(iso).getTime()) / 1000;
  if (seconds < 45) return translate(locale, "time.justNow");

  const formatter = new Intl.RelativeTimeFormat(locale, { numeric: "auto", style: "narrow" });
  const steps: [Intl.RelativeTimeFormatUnit, number][] = [
    ["second", 60],
    ["minute", 60],
    ["hour", 24],
    ["day", 7],
    ["week", 4.35],
    ["month", 12],
    ["year", Number.POSITIVE_INFINITY],
  ];

  let value = seconds;
  for (const [unit, divisor] of steps) {
    if (Math.abs(value) < divisor) return formatter.format(-Math.round(value), unit);
    value /= divisor;
  }
  return formatter.format(-Math.round(value), "year");
}

/** Duration as `m:ss` — for voice notes and video scrubbers. */
export function formatDuration(locale: Locale, seconds: number): string {
  const total = Math.max(0, Math.round(seconds));
  const minutes = Math.floor(total / 60);
  const remainder = total % 60;
  return `${formatNumber(locale, minutes)}:${remainder.toString().padStart(2, "0")}`;
}

export function negotiateLocale(header: string | null | undefined): Locale {
  if (!header) return "en";
  for (const chunk of header.split(",")) {
    const tag = chunk.split(";")[0]!.trim().toLowerCase();
    if ((LOCALES as readonly string[]).includes(tag)) return tag as Locale;
    const base = tag.split("-")[0]!;
    if ((LOCALES as readonly string[]).includes(base)) return base as Locale;
  }
  return "en";
}
