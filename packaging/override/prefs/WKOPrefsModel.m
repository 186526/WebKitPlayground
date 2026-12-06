#import "WKOPrefsModel.h"

static NSString *const WKOMainDomain = @"net.sunoaki.webkit-override";
static NSString *const WKOAppsDomain = @"net.sunoaki.webkit-override.apps";
static NSString *const WKOAppsJSONPath = @"/var/jb/var/lib/sunoaki/webkit-override/apps.json";
static NSString *const WKOOverrideDir = @"/var/jb/Library/WebKitOverride";
static NSString *const WKOBasebinConfigPath = @"/var/jb/basebin/config.plist";

NSString *const WKOSpecifierValueKey = @"wkoValue";
NSString *const WKOSpecifierChoiceKey = @"wkoChoice";
NSString *const WKOSpecifierSelectedKey = @"wkoSelected";
static NSString *const WKOSpecifierBundleIDKey = @"bundleID";

@implementation WKOApp
@end

@interface WKOPrefsModel ()
@property (nonatomic, readwrite) NSArray *apps;
@property (nonatomic, readwrite) BOOL enabled;
@property (nonatomic, readwrite) BOOL polyfillsHijack;
@property (nonatomic, copy) NSDictionary *appsDomain;
@property (nonatomic, copy) NSArray *searchPathProcesses;
@property (nonatomic, assign) BOOL frameworkPathDisabled;
@property (nonatomic, assign) BOOL headerInjectionEnabled;
@property (nonatomic, assign) BOOL basebinConfigReadable;
@end

@implementation WKOPrefsModel

+ (instancetype)sharedModel {
    static WKOPrefsModel *model = nil;
    static dispatch_once_t once;
    dispatch_once(&once, ^{ model = [[WKOPrefsModel alloc] init]; });
    return model;
}

- (instancetype)init {
    self = [super init];
    if (self) {
        [self reload];
    }
    return self;
}

#pragma mark - 读取

- (id)mainValueForKey:(NSString *)key {
    return CFBridgingRelease(CFPreferencesCopyAppValue((__bridge CFStringRef)key,
                                                      (__bridge CFStringRef)WKOMainDomain));
}

- (void)reloadAppsDomain {
    NSMutableDictionary *snapshot = [NSMutableDictionary dictionary];
    CFArrayRef keys = CFPreferencesCopyKeyList((__bridge CFStringRef)WKOAppsDomain,
                                               kCFPreferencesCurrentUser,
                                               kCFPreferencesAnyHost);
    if (keys) {
        for (NSString *key in (__bridge NSArray *)keys) {
            id value = CFBridgingRelease(CFPreferencesCopyAppValue((__bridge CFStringRef)key,
                                                                   (__bridge CFStringRef)WKOAppsDomain));
            if (value) {
                snapshot[key] = value;
            }
        }
        CFRelease(keys);
    }
    self.appsDomain = [snapshot copy];
}

- (void)reload {
    id enabledValue = [self mainValueForKey:@"enabled"];
    _enabled = enabledValue ? [enabledValue boolValue] : YES;

    id polyfillsValue = [self mainValueForKey:@"polyfillsSchemeHijack"];
    _polyfillsHijack = polyfillsValue ? [polyfillsValue boolValue] : NO;

    [self reloadAppsDomain];
    [self loadApps];
    [self loadBasebinConfig];
}

- (void)loadApps {
    NSData *data = [NSData dataWithContentsOfFile:WKOAppsJSONPath];
    if (!data) {
        self.apps = @[];
        return;
    }
    id parsed = [NSJSONSerialization JSONObjectWithData:data options:0 error:NULL];
    if (![parsed isKindOfClass:[NSDictionary class]]) {
        self.apps = @[];
        return;
    }

    NSMutableArray *apps = [NSMutableArray array];
    for (NSString *bundleID in (NSDictionary *)parsed) {
        NSDictionary *record = [(NSDictionary *)parsed objectForKey:bundleID];
        if (![record isKindOfClass:[NSDictionary class]]) {
            continue;
        }
        WKOApp *app = [[WKOApp alloc] init];
        app.bundleID = bundleID;

        NSString *displayName = [record objectForKey:@"displayName"];
        NSString *name = [record objectForKey:@"name"];
        app.displayName = ([displayName isKindOfClass:[NSString class]] && displayName.length > 0)
            ? displayName
            : ([name isKindOfClass:[NSString class]] && name.length > 0 ? name : bundleID);

        id isBrowserValue = [record objectForKey:@"isBrowser"];
        app.isBrowser = [isBrowserValue isKindOfClass:[NSNumber class]] ? [isBrowserValue boolValue] : NO;

        NSString *path = [record objectForKey:@"path"];
        app.primaryPath = [path isKindOfClass:[NSString class]] ? path : @"";

        id pathsValue = [record objectForKey:@"paths"];
        app.paths = [pathsValue isKindOfClass:[NSArray class]] ? pathsValue : @[];
        [apps addObject:app];
    }

    [apps sortUsingComparator:^NSComparisonResult(WKOApp *left, WKOApp *right) {
        if (left.isBrowser != right.isBrowser) {
            return left.isBrowser ? NSOrderedAscending : NSOrderedDescending;
        }
        NSComparisonResult nameOrder = [left.displayName localizedStandardCompare:right.displayName];
        if (nameOrder != NSOrderedSame) {
            return nameOrder;
        }
        return [left.bundleID compare:right.bundleID];
    }];
    self.apps = [apps copy];
}

- (void)loadBasebinConfig {
    self.basebinConfigReadable = NO;
    self.searchPathProcesses = @[];
    self.frameworkPathDisabled = NO;
    self.headerInjectionEnabled = NO;

    NSData *data = [NSData dataWithContentsOfFile:WKOBasebinConfigPath];
    if (!data) {
        return;
    }
    id parsed = [NSPropertyListSerialization propertyListWithData:data
                                                          options:NSPropertyListImmutable
                                                           format:NULL
                                                            error:NULL];
    if (![parsed isKindOfClass:[NSDictionary class]]) {
        return;
    }
    NSDictionary *config = (NSDictionary *)parsed;
    NSArray *processes = [config objectForKey:@"UISearchPathProcesses"];
    if ([processes isKindOfClass:[NSArray class]]) {
        self.searchPathProcesses = processes;
    }
    self.frameworkPathDisabled = [self boolFromConfigValue:[config objectForKey:@"DisableJBFrameworkPath"]];
    self.headerInjectionEnabled = [self boolFromConfigValue:[config objectForKey:@"PolyfillsHeaderInjectionEnabled"]];
    self.basebinConfigReadable = YES;
}

- (BOOL)boolFromConfigValue:(id)value {
    if ([value isKindOfClass:[NSNumber class]]) {
        return [value boolValue];
    }
    if ([value isKindOfClass:[NSString class]]) {
        NSString *text = [(NSString *)value lowercaseString];
        return [text isEqualToString:@"true"] || [text isEqualToString:@"1"];
    }
    return NO;
}

- (WKOApp *)appForBundleID:(NSString *)bundleID {
    for (WKOApp *app in self.apps) {
        if ([app.bundleID isEqualToString:bundleID]) {
            return app;
        }
    }
    return nil;
}

#pragma mark - 状态计算

- (BOOL)overrideDirectoryPresent {
    BOOL isDirectory = NO;
    BOOL exists = [[NSFileManager defaultManager] fileExistsAtPath:WKOOverrideDir isDirectory:&isDirectory];
    return exists && isDirectory;
}

- (NSString *)runStatusText {
    if (!self.enabled) {
        return @"已停用";
    }
    if (![self overrideDirectoryPresent]) {
        return @"目录缺失";
    }
    if (self.frameworkPathDisabled) {
        return @"已停用";
    }
    return @"正常生效";
}

- (NSString *)overrideDirectoryState {
    return [self overrideDirectoryPresent] ? @"在位" : @"缺失";
}

- (BOOL)hasExplicitValueForApp:(WKOApp *)app {
    return [self.appsDomain objectForKey:app.bundleID] != nil;
}

// 与 override_merge.default_for() 同一规则：缺键等于跟随默认，默认全开。
- (BOOL)defaultEnabledForApp:(WKOApp *)app {
    return YES;
}

- (BOOL)isAppEnabled:(WKOApp *)app {
    id value = [self.appsDomain objectForKey:app.bundleID];
    if ([value isKindOfClass:[NSNumber class]]) {
        return [value boolValue];
    }
    return [self defaultEnabledForApp:app];
}

- (NSString *)statusLabelForApp:(WKOApp *)app {
    id value = [self.appsDomain objectForKey:app.bundleID];
    if ([value isKindOfClass:[NSNumber class]]) {
        return [value boolValue] ? @"已启用" : @"已停用";
    }
    return [self defaultEnabledForApp:app] ? @"默认启用" : @"未启用";
}

- (NSInteger)hitCountForApp:(WKOApp *)app {
    NSMutableSet *appPaths = [NSMutableSet setWithArray:app.paths];
    if (app.primaryPath.length > 0) {
        [appPaths addObject:app.primaryPath];
    }
    NSInteger hits = 0;
    for (NSString *processPath in self.searchPathProcesses) {
        if ([appPaths containsObject:processPath]) {
            hits += 1;
        }
    }
    return hits;
}

- (BOOL)allPathsHitForApp:(WKOApp *)app {
    if (app.paths.count == 0) {
        return NO;
    }
    NSSet *processes = [NSSet setWithArray:self.searchPathProcesses];
    for (NSString *path in app.paths) {
        if (![processes containsObject:path]) {
            return NO;
        }
    }
    return YES;
}

- (NSString *)actualStateForApp:(WKOApp *)app {
    if (!self.enabled) {
        return @"未生效（总开关关闭）";
    }
    id value = [self.appsDomain objectForKey:app.bundleID];
    if ([value isKindOfClass:[NSNumber class]] && ![value boolValue]) {
        return @"未生效（开关关闭）";
    }
    if (![self allPathsHitForApp:app]) {
        return @"未生效（未命中名单）";
    }
    return @"将会注入";
}

// 与 override_merge.describe_counts() 一致：只按应用开关与默认规则统计，
// 不乘总开关；总开关状态由 L1 的「运行状态」单独表达。
- (NSInteger)enabledAppCount {
    NSInteger count = 0;
    for (WKOApp *app in self.apps) {
        if ([self isAppEnabled:app]) {
            count += 1;
        }
    }
    return count;
}

- (NSInteger)appCount {
    return (NSInteger)self.apps.count;
}

- (NSInteger)searchPathCount {
    return (NSInteger)self.searchPathProcesses.count;
}

#pragma mark - 写入

- (void)writeMainValue:(id)value forKey:(NSString *)key {
    CFPreferencesSetAppValue((__bridge CFStringRef)key,
                             (__bridge CFTypeRef)value,
                             (__bridge CFStringRef)WKOMainDomain);
    CFPreferencesAppSynchronize((__bridge CFStringRef)WKOMainDomain);
}

- (void)writeAppsValue:(id)value forKey:(NSString *)key {
    CFPreferencesSetAppValue((__bridge CFStringRef)key,
                             (__bridge CFTypeRef)value,
                             (__bridge CFStringRef)WKOAppsDomain);
    CFPreferencesAppSynchronize((__bridge CFStringRef)WKOAppsDomain);
}

- (void)setEnabled:(BOOL)enabled {
    _enabled = enabled;
    [self writeMainValue:@(enabled) forKey:@"enabled"];
}

- (void)setPolyfillsHijack:(BOOL)on {
    _polyfillsHijack = on;
    [self writeMainValue:@(on) forKey:@"polyfillsSchemeHijack"];
}

- (void)setApp:(WKOApp *)app enabled:(BOOL)on {
    [self writeAppsValue:@(on) forKey:app.bundleID];
    NSMutableDictionary *snapshot = [self.appsDomain mutableCopy];
    snapshot[app.bundleID] = @(on);
    self.appsDomain = [snapshot copy];
}

- (void)resetApp:(WKOApp *)app {
    [self writeAppsValue:nil forKey:app.bundleID];
    NSMutableDictionary *snapshot = [self.appsDomain mutableCopy];
    [snapshot removeObjectForKey:app.bundleID];
    self.appsDomain = [snapshot copy];
}

- (void)resetAll {
    for (NSString *key in [self.appsDomain allKeys]) {
        [self writeAppsValue:nil forKey:key];
    }
    self.appsDomain = @{};
    [self writeMainValue:@YES forKey:@"enabled"];
    [self writeMainValue:@NO forKey:@"polyfillsSchemeHijack"];
    _enabled = YES;
    _polyfillsHijack = NO;
}

@end

#pragma mark - specifier 装配

// PSSpecifier 的 cell/edit 参数是 PSTableCellType 枚举值，不是类对象。传类指针时
// 该字段会变成指针低 32 位，框架把它当未知类型，单元格退化成普通 UITableViewCell。
// 取值来自设备上 +[PSTableCell cellClassForSpecifier:] 逐个读回。
enum {
    WKOCellNone = 0,        // PSGroupCell
    WKOCellLink = 1,        // PSLinkCell，由框架给出右侧 > 指示符
    WKOCellTitleValue = 4,  // PSTitleValueCell，右侧值走 PSTableCell -setValue:
    WKOCellSwitch = 6,      // PSSwitchCell，框架自建 UISwitch 并调 getter/setter
    WKOCellEditText = 8,    // PSEditTextCell，右侧为可编辑文本框
    WKOCellButton = 13,     // PSButtonCell，点击由控制器派发 buttonAction
};

@implementation PSSpecifier (WKOBuild)

+ (instancetype)wkoGroupNamed:(NSString *)name footer:(NSString *)footer {
    PSSpecifier *group = [PSSpecifier groupSpecifierWithName:name ?: @""];
    if (footer.length > 0) {
        [group setProperty:footer forKey:@"footerText"];
    }
    return group;
}

+ (instancetype)wkoGroupWithFooter:(NSString *)footer {
    return [self wkoGroupNamed:nil footer:footer];
}

+ (instancetype)wkoValueRowNamed:(NSString *)name value:(NSString *)value identifier:(NSString *)identifier {
    PSSpecifier *specifier = [PSSpecifier preferenceSpecifierNamed:name
                                                            target:nil set:NULL get:NULL detail:nil
                                                              cell:WKOCellTitleValue edit:WKOCellNone];
    if (value.length > 0) {
        [specifier setProperty:value forKey:WKOSpecifierValueKey];
    }
    [specifier setProperty:identifier forKey:@"id"];
    return specifier;
}

+ (instancetype)wkoSwitchRowNamed:(NSString *)name
                           target:(id)target
                              get:(SEL)get
                              set:(SEL)set
                       identifier:(NSString *)identifier {
    PSSpecifier *specifier = [PSSpecifier preferenceSpecifierNamed:name
                                                            target:target set:set get:get detail:nil
                                                              cell:WKOCellSwitch edit:WKOCellNone];
    [specifier setProperty:identifier forKey:@"id"];
    return specifier;
}

+ (instancetype)wkoButtonRowNamed:(NSString *)name
                           target:(id)target
                           action:(SEL)action
                       identifier:(NSString *)identifier {
    PSSpecifier *specifier = [PSSpecifier preferenceSpecifierNamed:name
                                                            target:target set:NULL get:NULL detail:nil
                                                              cell:WKOCellButton edit:WKOCellNone];
    [specifier setButtonAction:action];
    [specifier setProperty:identifier forKey:@"id"];
    return specifier;
}

+ (instancetype)wkoEditRowNamed:(NSString *)name
                    placeholder:(NSString *)placeholder
                         target:(id)target
                            get:(SEL)get
                            set:(SEL)set
                     identifier:(NSString *)identifier {
    PSSpecifier *specifier = [PSSpecifier preferenceSpecifierNamed:name
                                                            target:target set:set get:get detail:nil
                                                              cell:WKOCellEditText edit:WKOCellEditText];
    [specifier setProperty:placeholder forKey:@"placeholder"];
    [specifier setProperty:identifier forKey:@"id"];
    return specifier;
}

+ (instancetype)wkoChoiceRowNamed:(NSString *)name
                         selected:(BOOL)selected
                           target:(id)target
                           action:(SEL)action
                       identifier:(NSString *)identifier {
    PSSpecifier *specifier = [PSSpecifier preferenceSpecifierNamed:name
                                                            target:target set:NULL get:NULL detail:nil
                                                              cell:WKOCellTitleValue edit:WKOCellNone];
    [specifier setButtonAction:action];
    [specifier setProperty:identifier forKey:WKOSpecifierChoiceKey];
    [specifier setProperty:identifier forKey:@"id"];
    if (selected) {
        [specifier setProperty:@YES forKey:WKOSpecifierSelectedKey];
    }
    return specifier;
}

+ (instancetype)wkoChildRowNamed:(NSString *)name
                           value:(NSString *)value
                     detailClass:(Class)detailClass
                        bundleID:(NSString *)bundleID
                      identifier:(NSString *)identifier {
    PSSpecifier *specifier = [PSSpecifier preferenceSpecifierNamed:name
                                                            target:nil set:NULL get:NULL detail:nil
                                                              cell:WKOCellLink edit:WKOCellNone];
    [specifier setDetailControllerClass:detailClass];
    if (value.length > 0) {
        [specifier setProperty:value forKey:WKOSpecifierValueKey];
    }
    [specifier setProperty:identifier forKey:@"id"];
    if (bundleID.length > 0) {
        [specifier setProperty:bundleID forKey:WKOSpecifierBundleIDKey];
    }
    return specifier;
}

@end

#pragma mark - 控制器基类

@interface WKOBaseListController ()
@property (nonatomic, copy) NSArray *wkoSpecifiers;
@end

@implementation WKOBaseListController

- (WKOPrefsModel *)model {
    return [WKOPrefsModel sharedModel];
}

- (NSArray *)buildSpecifierList {
    return @[];
}

// PSListController 的 -loadView 直接读 _specifiers ivar 建分组索引，不走 -specifiers，
// 因此必须在 super 之前把数组写进该 ivar，否则 _groups 恒为 nil、分组数恒为 0。
- (void)loadView {
    self.wkoSpecifiers = [self buildSpecifierList];
    [self setValue:self.wkoSpecifiers forKey:@"_specifiers"];
    [super loadView];
}

- (NSArray *)specifiers {
    return self.wkoSpecifiers ?: [super specifiers];
}

// 刷新时不能退回 -reloadSpecifiers：它只重画表格，不按新数组重建分组索引，
// 刷新后 sections 会变成 0。 -setSpecifiers: 会重建分组索引。
- (void)refreshSpecifiers {
    self.wkoSpecifiers = [self buildSpecifierList];
    [self setSpecifiers:self.wkoSpecifiers];
}

- (void)viewWillAppear:(BOOL)animated {
    [super viewWillAppear:animated];
    [[self model] reload];
    [self refreshSpecifiers];
}

// 只做三件事：把右侧文案交给 PSTableCell 的 detailTextLabel（框架的
// refreshCellContentsWithSpecifier: 不读 specifier 的 value），给选项行打勾，
// 给搜索框设占位符。开关与右侧 > 指示符都由框架按 cell 值自己画。
- (UITableViewCell *)tableView:(UITableView *)tableView cellForRowAtIndexPath:(NSIndexPath *)indexPath {
    UITableViewCell *cell = [super tableView:tableView cellForRowAtIndexPath:indexPath];
    PSSpecifier *specifier = [self specifierAtIndexPath:indexPath];
    if (!specifier) {
        return cell;
    }

    int cellType = [specifier cellType];
    BOOL isChoice = [specifier propertyForKey:WKOSpecifierChoiceKey] != nil;

    NSString *value = [specifier propertyForKey:WKOSpecifierValueKey];
    if ([value isKindOfClass:[NSString class]] && value.length > 0
        && (cellType == WKOCellTitleValue || cellType == WKOCellLink)
        && [cell respondsToSelector:@selector(setValue:)]) {
        [(PSTableCell *)cell setValue:value];
    }

    if (cellType == WKOCellTitleValue && !isChoice) {
        cell.selectionStyle = UITableViewCellSelectionStyleNone;
    }

    if (isChoice) {
        BOOL selected = [[specifier propertyForKey:WKOSpecifierSelectedKey] boolValue];
        cell.accessoryType = selected ? UITableViewCellAccessoryCheckmark
                                      : UITableViewCellAccessoryNone;
    }

    if ([cell isKindOfClass:[PSEditableTableCell class]]) {
        NSString *placeholder = [specifier propertyForKey:@"placeholder"];
        if ([placeholder isKindOfClass:[NSString class]] && placeholder.length > 0) {
            [(PSEditableTableCell *)cell setPlaceholderText:placeholder];
        }
    }
    return cell;
}

// 按钮行（cell 13）与选项行（cell 4 + 勾选）都带 buttonAction；子页入口带
// detailControllerClass。其余行不可点。
- (void)tableView:(UITableView *)tableView didSelectRowAtIndexPath:(NSIndexPath *)indexPath {
    PSSpecifier *specifier = [self specifierAtIndexPath:indexPath];
    if (!specifier) {
        return;
    }
    [tableView deselectRowAtIndexPath:indexPath animated:YES];

    SEL action = [specifier buttonAction];
    if (action) {
        id target = [specifier target] ?: self;
        if (![target respondsToSelector:action]) {
            return;
        }
        IMP imp = [target methodForSelector:action];
        void (*call)(id, SEL, id) = (void *)imp;
        call(target, action, specifier);
        return;
    }

    Class detailClass = [specifier detailControllerClass];
    if (detailClass) {
        UIViewController *controller = [[detailClass alloc] init];
        if ([controller respondsToSelector:NSSelectorFromString(@"setSpecifier:")]) {
            [(id)controller performSelector:NSSelectorFromString(@"setSpecifier:") withObject:specifier];
        }
        [self pushController:controller animate:YES];
    }
}

@end
