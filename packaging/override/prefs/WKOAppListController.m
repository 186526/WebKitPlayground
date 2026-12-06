#import "WKOPrefsModel.h"

static NSString *const WKOScopeCommon = @"common";
static NSString *const WKOScopeAll = @"all";
static NSString *const WKOScopeEnabled = @"enabled";
static NSString *const WKOScopeBrowsers = @"browsers";

static NSString *const WKOOtherGroupTitle = @"#";
static NSString *const WKOSearchGroupTitle = @"搜索结果";

@interface WKOAppListController ()
@property (nonatomic, copy) NSString *searchText;
@property (nonatomic, copy) NSString *scope;
@property (nonatomic, copy) NSArray *cachedApps;
@end

@implementation WKOAppListController

- (instancetype)init {
    self = [super init];
    if (self) {
        self.title = @"应用列表";
        self.searchText = @"";
        self.scope = WKOScopeCommon;
        self.cachedApps = [[self model] apps];
    }
    return self;
}

- (void)viewWillAppear:(BOOL)animated {
    [super viewWillAppear:animated];
    self.cachedApps = [[self model] apps];
}

- (NSArray *)buildSpecifierList {
    NSMutableArray *list = [NSMutableArray array];
    [list addObject:[PSSpecifier wkoGroupNamed:@"筛选与搜索"
                                        footer:@"支持按应用名称或包名搜索。"]];
    [list addObject:[PSSpecifier wkoEditRowNamed:@"搜索应用"
                                     placeholder:@"输入名称或包名"
                                          target:self
                                             get:@selector(readSearchText)
                                             set:@selector(writeSearchText:)
                                      identifier:@"search"]];
    [list addObject:[self scopeRowTitled:@"常用与已启用" scope:WKOScopeCommon]];
    [list addObject:[self scopeRowTitled:@"全部应用" scope:WKOScopeAll]];
    [list addObject:[self scopeRowTitled:@"仅已启用" scope:WKOScopeEnabled]];
    [list addObject:[self scopeRowTitled:@"仅浏览器" scope:WKOScopeBrowsers]];

    NSArray *matches = [self filteredApps];
    if (matches.count == 0) {
        [list addObject:[PSSpecifier wkoGroupWithFooter:nil]];
        [list addObject:[PSSpecifier wkoValueRowNamed:@"未找到匹配的应用"
                                                value:@""
                                           identifier:@"empty"]];
        return list;
    }

    if ([self isSearching]) {
        [list addObject:[PSSpecifier wkoGroupNamed:WKOSearchGroupTitle footer:nil]];
        for (WKOApp *app in matches) {
            [list addObject:[self rowForApp:app]];
        }
        return list;
    }

    if ([self.scope isEqualToString:WKOScopeAll]) {
        NSString *currentTitle = nil;
        for (WKOApp *app in [self sortedAlphabetically:matches]) {
            NSString *title = [self alphabetKeyForApp:app];
            if (![title isEqualToString:currentTitle ?: @""]) {
                [list addObject:[PSSpecifier wkoGroupNamed:title footer:nil]];
                currentTitle = title;
            }
            [list addObject:[self rowForApp:app]];
        }
        return list;
    }

    if ([self.scope isEqualToString:WKOScopeCommon]) {
        NSArray *enabled = [self appsIn:matches matching:^BOOL(WKOApp *app) {
            return !app.isBrowser && [[self model] isAppEnabled:app];
        }];
        NSArray *browsers = [self appsIn:matches matching:^BOOL(WKOApp *app) {
            return app.isBrowser;
        }];
        if (enabled.count > 0) {
            [list addObject:[PSSpecifier wkoGroupNamed:@"已启用" footer:nil]];
            for (WKOApp *app in enabled) {
                [list addObject:[self rowForApp:app]];
            }
        }
        if (browsers.count > 0) {
            [list addObject:[PSSpecifier wkoGroupNamed:@"浏览器" footer:nil]];
            for (WKOApp *app in browsers) {
                [list addObject:[self rowForApp:app]];
            }
        }
        return list;
    }

    NSString *title = [self.scope isEqualToString:WKOScopeBrowsers] ? @"浏览器" : @"已启用";
    [list addObject:[PSSpecifier wkoGroupNamed:title footer:nil]];
    for (WKOApp *app in matches) {
        [list addObject:[self rowForApp:app]];
    }
    return list;
}

- (NSArray *)appsIn:(NSArray *)apps matching:(BOOL (^)(WKOApp *app))predicate {
    NSMutableArray *result = [NSMutableArray array];
    for (WKOApp *app in apps) {
        if (predicate(app)) {
            [result addObject:app];
        }
    }
    return result;
}

- (PSSpecifier *)rowForApp:(WKOApp *)app {
    return [PSSpecifier wkoChildRowNamed:app.displayName
                                   value:[[self model] statusLabelForApp:app]
                             detailClass:[WKOAppDetailController class]
                                bundleID:app.bundleID
                              identifier:app.bundleID];
}

- (PSSpecifier *)scopeRowTitled:(NSString *)title scope:(NSString *)scope {
    return [PSSpecifier wkoChoiceRowNamed:title
                                 selected:[self.scope isEqualToString:scope]
                                   target:self
                                   action:@selector(selectScope:)
                               identifier:scope];
}

- (void)selectScope:(PSSpecifier *)specifier {
    id scope = [specifier propertyForKey:WKOSpecifierChoiceKey];
    if ([scope isKindOfClass:[NSString class]]) {
        self.scope = scope;
    }
    [self refreshSpecifiers];
}

- (BOOL)isSearching {
    return self.searchText.length > 0;
}

- (NSString *)alphabetKeyForApp:(WKOApp *)app {
    NSString *name = app.displayName;
    if (name.length == 0) {
        return WKOOtherGroupTitle;
    }
    unichar first = [name characterAtIndex:0];
    if ((first >= 'a' && first <= 'z') || (first >= 'A' && first <= 'Z')) {
        return [[NSString stringWithCharacters:&first length:1] uppercaseString];
    }
    return WKOOtherGroupTitle;
}

// 单组视图内部按显示名升序，浏览器与已启用两段都复用这里。
- (NSArray *)sortedAlphabetically:(NSArray *)apps {
    return [apps sortedArrayUsingComparator:^NSComparisonResult(WKOApp *left, WKOApp *right) {
        NSComparisonResult nameOrder = [left.displayName localizedCaseInsensitiveCompare:right.displayName];
        if (nameOrder != NSOrderedSame) {
            return nameOrder;
        }
        return [left.bundleID compare:right.bundleID];
    }];
}

- (NSArray *)filteredApps {
    NSString *needle = [self.searchText lowercaseString];
    if (needle.length == 0) {
        NSArray *sorted = [self sortedAlphabetically:self.cachedApps];
        if ([self.scope isEqualToString:WKOScopeAll] || [self.scope isEqualToString:WKOScopeCommon]) {
            return sorted;
        }
        BOOL wantBrowsers = [self.scope isEqualToString:WKOScopeBrowsers];
        return [self appsIn:sorted matching:^BOOL(WKOApp *app) {
            if (wantBrowsers) {
                return app.isBrowser;
            }
            return [[self model] isAppEnabled:app];
        }];
    }

    NSMutableArray *result = [NSMutableArray array];
    for (WKOApp *app in self.cachedApps) {
        BOOL nameMatch = [app.displayName rangeOfString:needle
                                               options:NSCaseInsensitiveSearch].location != NSNotFound;
        BOOL bundleMatch = [app.bundleID rangeOfString:needle
                                              options:NSCaseInsensitiveSearch].location != NSNotFound;
        if (nameMatch || bundleMatch) {
            [result addObject:app];
        }
    }
    [result sortUsingComparator:^NSComparisonResult(WKOApp *left, WKOApp *right) {
        NSInteger leftRank = [self prefixRankForApp:left needle:needle];
        NSInteger rightRank = [self prefixRankForApp:right needle:needle];
        if (leftRank != rightRank) {
            return leftRank < rightRank ? NSOrderedAscending : NSOrderedDescending;
        }
        NSComparisonResult nameOrder = [left.displayName localizedCaseInsensitiveCompare:right.displayName];
        if (nameOrder != NSOrderedSame) {
            return nameOrder;
        }
        return [left.bundleID compare:right.bundleID];
    }];
    return result;
}

// 名称或包名以关键字开头算前缀命中，排在只在中途命中的条目之前。
- (NSInteger)prefixRankForApp:(WKOApp *)app needle:(NSString *)needle {
    if ([app.displayName.lowercaseString hasPrefix:needle]) {
        return 0;
    }
    if ([app.bundleID.lowercaseString hasPrefix:needle]) {
        return 1;
    }
    if ([app.displayName.lowercaseString containsString:needle]) {
        return 2;
    }
    return 3;
}

- (id)readSearchText {
    return self.searchText ?: @"";
}

- (void)writeSearchText:(id)value {
    self.searchText = [value isKindOfClass:[NSString class]] ? value : @"";
    [self refreshSpecifiers];
}

@end
