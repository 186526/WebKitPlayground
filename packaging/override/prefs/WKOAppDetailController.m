#import "WKOPrefsModel.h"

@interface WKOAppDetailController ()
@property (nonatomic, copy) NSString *bundleID;
@end

@implementation WKOAppDetailController

- (void)setSpecifier:(PSSpecifier *)specifier {
    [super setSpecifier:specifier];
    id bundleID = [specifier propertyForKey:@"bundleID"];
    self.bundleID = [bundleID isKindOfClass:[NSString class]] ? bundleID : nil;
}

- (WKOApp *)app {
    return self.bundleID.length > 0 ? [[self model] appForBundleID:self.bundleID] : nil;
}

- (void)viewDidLoad {
    [super viewDidLoad];
    WKOApp *app = [self app];
    if (app) {
        self.title = app.displayName;
    }
}

- (NSArray *)buildSpecifierList {
    WKOApp *app = [self app];
    NSMutableArray *list = [NSMutableArray array];
    if (!app) {
        [list addObject:[PSSpecifier wkoGroupWithFooter:nil]];
        [list addObject:[PSSpecifier wkoValueRowNamed:@"应用信息缺失" value:@"" identifier:@"missing"]];
        return list;
    }

    [list addObject:[PSSpecifier wkoGroupNamed:@"注入控制"
                                        footer:@"修改后重开该应用即可生效。"]];
    [list addObject:[PSSpecifier wkoSwitchRowNamed:@"启用 WebKit 覆盖"
                                            target:self
                                               get:@selector(readPreferenceValue:)
                                               set:@selector(setPreferenceValue:specifier:)
                                        identifier:@"app-enabled"]];
    [list addObject:[PSSpecifier wkoButtonRowNamed:@"恢复默认"
                                            target:self
                                            action:@selector(restoreDefault:)
                                        identifier:@"restore"]];

    WKOPrefsModel *model = [self model];
    NSInteger hitCount = [model hitCountForApp:app];
    NSString *hitText = (hitCount > 0)
        ? [NSString stringWithFormat:@"命中 %ld 条路径", (long)hitCount]
        : @"未命中";

    [list addObject:[PSSpecifier wkoGroupNamed:@"应用信息"
                                        footer:@"命中名单且开关开启时才会注入。"]];
    [list addObject:[PSSpecifier wkoValueRowNamed:@"包名"
                                            value:app.bundleID
                                       identifier:@"bundle-id"]];
    [list addObject:[PSSpecifier wkoValueRowNamed:@"默认策略"
                                            value:([model defaultEnabledForApp:app] ? @"默认开启" : @"默认关闭")
                                       identifier:@"default-policy"]];
    [list addObject:[PSSpecifier wkoValueRowNamed:@"名单命中"
                                            value:hitText
                                       identifier:@"hits"]];
    [list addObject:[PSSpecifier wkoValueRowNamed:@"实际状态"
                                            value:[model actualStateForApp:app]
                                       identifier:@"actual-state"]];
    return list;
}

- (id)readPreferenceValue:(PSSpecifier *)specifier {
    WKOApp *app = [self app];
    return @(app ? [[self model] isAppEnabled:app] : NO);
}

- (void)setPreferenceValue:(id)value specifier:(PSSpecifier *)specifier {
    WKOApp *app = [self app];
    if (!app) {
        return;
    }
    if (![value boolValue]) {
        [[self model] setApp:app enabled:NO];
        [self refreshSpecifiers];
        return;
    }
    if (app.isBrowser) {
        [[self model] setApp:app enabled:YES];
        [self refreshSpecifiers];
        return;
    }
    UIAlertController *alert = [UIAlertController
        alertControllerWithTitle:nil
                         message:@"非浏览器开启可能闪退，确认为你选中的应用开启吗？"
                  preferredStyle:UIAlertControllerStyleAlert];
    [alert addAction:[UIAlertAction actionWithTitle:@"确认开启"
                                              style:UIAlertActionStyleDestructive
                                            handler:^(UIAlertAction *action) {
        [[self model] setApp:app enabled:YES];
        [self refreshSpecifiers];
    }]];
    [alert addAction:[UIAlertAction actionWithTitle:@"取消"
                                              style:UIAlertActionStyleCancel
                                            handler:^(UIAlertAction *action) {
        [self refreshSpecifiers];
    }]];
    [self presentViewController:alert animated:YES completion:nil];
}

- (void)restoreDefault:(PSSpecifier *)specifier {
    WKOApp *app = [self app];
    if (!app) {
        return;
    }
    [[self model] resetApp:app];
    [self refreshSpecifiers];
}

@end
