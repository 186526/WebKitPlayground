#import "WKOPrefsModel.h"

@implementation WKODiagnosticsController

- (instancetype)init {
    self = [super init];
    if (self) {
        self.title = @"诊断与内部状态";
    }
    return self;
}

- (NSArray *)buildSpecifierList {
    WKOPrefsModel *model = [self model];
    NSMutableArray *list = [NSMutableArray array];

    [list addObject:[PSSpecifier wkoGroupNamed:@"运行环境"
                                        footer:@"以下为只读状态，不可直接修改。"]];
    [list addObject:[PSSpecifier wkoValueRowNamed:@"覆盖目录"
                                            value:[model overrideDirectoryState]
                                       identifier:@"override-dir"]];
    [list addObject:[PSSpecifier wkoValueRowNamed:@"脚本引擎"
                                            value:@"JIT 与 WASM 自动生效"
                                       identifier:@"script-engine"]];
    [list addObject:[PSSpecifier wkoValueRowNamed:@"收录应用"
                                            value:[NSString stringWithFormat:@"%ld 个", (long)[model appCount]]
                                       identifier:@"app-count"]];

    [list addObject:[PSSpecifier wkoGroupNamed:@"内部配置"
                                        footer:@"由插件自动维护，无需手动调整。"]];
    BOOL configReadable = [model basebinConfigReadable];
    NSString *searchPathValue = configReadable
        ? [NSString stringWithFormat:@"%ld 条", (long)[model searchPathCount]]
        : @"不可读";
    [list addObject:[PSSpecifier wkoValueRowNamed:@"名单路径"
                                            value:searchPathValue
                                       identifier:@"search-path"]];
    NSString *frameworkValue = configReadable
        ? ([model frameworkPathDisabled] ? @"已开启" : @"未开启")
        : @"不可读";
    [list addObject:[PSSpecifier wkoValueRowNamed:@"框架屏蔽"
                                            value:frameworkValue
                                       identifier:@"framework-path"]];
    NSString *headerValue = configReadable
        ? ([model headerInjectionEnabled] ? @"已开启" : @"未开启")
        : @"不可读";
    [list addObject:[PSSpecifier wkoValueRowNamed:@"请求头注入"
                                            value:headerValue
                                       identifier:@"header-injection"]];
    return list;
}

@end
